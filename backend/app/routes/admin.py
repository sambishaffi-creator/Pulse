from datetime import datetime
from app.utils.time_utils import utcnow
from flask import Blueprint, request, jsonify, g
from sqlalchemy import func
from app.extensions import db
from app.models import User, Role, Unit, Topic, QuizSession, PDFUpload, SystemSetting, DocumentProcessingJob, DocumentBackupArtifact
from app.utils.auth_utils import admin_required
from app.services.superadmin_guard import ensure_mutable, ProtectedAccountError
from app.services.audit import log_action
from app.services.email_service import send_account_event

admin_bp = Blueprint("admin", __name__, url_prefix="/api/admin")


@admin_bp.get("/users")
@admin_required
def list_students():
    """Administrators oversee STUDENT accounts only (SRS 2.3.2 - admins do
    not manage other admins; that is reserved for the Super Administrator,
    see routes/superadmin.py).

    Capped at 2000 rows as a memory/payload safety net rather than true
    pagination - the admin UI has no page controls yet, so returning a
    truncated flat list would silently hide users past the cap. Add
    page/per_page params here and a paginated table in
    frontend/src/pages/admin/StudentManagement.jsx together, as one change,
    before a deployment's student count gets anywhere near this cap.
    """
    students = User.query.filter_by(role=Role.STUDENT).order_by(User.created_at.desc()).limit(2000).all()
    return jsonify({"users": [s.to_dict() for s in students]}), 200


@admin_bp.patch("/users/<int:user_id>/status")
@admin_required
def toggle_student_status(user_id):
    target = db.session.get(User, user_id)
    if not target or target.role != Role.STUDENT:
        return jsonify({"error": "Student account not found."}), 404

    try:
        ensure_mutable(target)
    except ProtectedAccountError as e:
        return jsonify({"error": str(e)}), 403

    data = request.get_json(silent=True) or {}
    target.is_active = bool(data.get("is_active", not target.is_active))
    db.session.commit()
    log_action(g.current_user, "toggle_student_status", "user", target.id, f"is_active={target.is_active}")
    if target.email_verified:
        send_account_event(target, "account_status_changed", "Account status changed", f"Your StudyPulse account has been {'activated' if target.is_active else 'deactivated'} by an administrator.", critical=True, event_key=f"account-status-{target.id}-{int(target.is_active)}-{int(utcnow().timestamp())}")
    return jsonify({"message": "Student status updated.", "user": target.to_dict()}), 200


@admin_bp.get("/analytics")
@admin_required
def system_analytics():
    # Aggregate in SQL rather than pulling every student/topic row into
    # Python just to sum/average/count them - this used to load the entire
    # students and topics tables into memory on every dashboard refresh,
    # which gets slower (and more memory-hungry) as the school grows even
    # though the endpoint only ever needed four numbers.
    total_students = User.query.filter_by(role=Role.STUDENT).count()
    active_count = User.query.filter_by(role=Role.STUDENT, is_active=True).count()
    avg_mastery = db.session.query(func.avg(Topic.mastery_score)).scalar()
    avg_mastery = round(float(avg_mastery), 1) if avg_mastery is not None else 0.0
    total_quizzes = QuizSession.query.count()
    total_units = Unit.query.count()

    return jsonify({
        "total_students": total_students,
        "active_students": active_count,
        "average_mastery": avg_mastery,
        "total_quizzes_taken": total_quizzes,
        "total_units_created": total_units,
    }), 200


@admin_bp.get("/settings")
@admin_required
def get_settings():
    threshold = db.session.get(SystemSetting, "mastery_threshold")
    return jsonify({"mastery_threshold": float(threshold.value) if threshold else 70.0}), 200


@admin_bp.put("/settings/mastery-threshold")
@admin_required
def set_mastery_threshold():
    data = request.get_json(silent=True) or {}
    try:
        value = float(data.get("value"))
        if not (0 <= value <= 100):
            raise ValueError
    except (TypeError, ValueError):
        return jsonify({"error": "Mastery threshold must be a number between 0 and 100."}), 400

    setting = db.session.get(SystemSetting, "mastery_threshold")
    if setting:
        setting.value = str(value)
    else:
        db.session.add(SystemSetting(key="mastery_threshold", value=str(value)))
    db.session.commit()
    log_action(g.current_user, "set_mastery_threshold", "system_setting", None, f"value={value}")
    return jsonify({"message": "Mastery threshold updated.", "mastery_threshold": value}), 200


@admin_bp.get("/content/uploads")
@admin_required
def list_uploads():
    uploads = PDFUpload.query.order_by(PDFUpload.upload_date.desc()).limit(200).all()
    return jsonify({"uploads": [
        {**u.as_dict(), "topic_name": u.topic.topic_name if u.topic else None} for u in uploads
    ]}), 200


@admin_bp.delete("/content/uploads/<int:upload_id>")
@admin_required
def remove_upload(upload_id):
    upload = db.session.get(PDFUpload, upload_id)
    if not upload:
        return jsonify({"error": "Upload not found."}), 404
    db.session.delete(upload)
    db.session.commit()
    log_action(g.current_user, "remove_content", "pdf_upload", upload_id)
    return jsonify({"message": "Content removed for acceptable-use policy violation."}), 200


@admin_bp.get("/content/uploads/<int:upload_id>/processing")
@admin_required
def document_processing_status(upload_id):
    upload = db.session.get(PDFUpload, upload_id)
    if not upload:
        return jsonify({"error": "Upload not found."}), 404
    job = DocumentProcessingJob.query.filter_by(document_id=upload_id).first()
    artifacts = DocumentBackupArtifact.query.filter_by(document_id=upload_id).order_by(DocumentBackupArtifact.created_at.asc()).all()
    return jsonify({
        "upload": upload.as_dict(),
        "job": {"stage": job.stage, "status": job.status, "attempt_count": job.attempt_count, "checkpoint": job.checkpoint, "last_error": job.last_error, "started_at": job.started_at.isoformat() if job.started_at else None, "completed_at": job.completed_at.isoformat() if job.completed_at else None} if job else None,
        "backups": [{"id": a.id, "type": a.artifact_type, "version": a.version, "sha256": a.sha256, "size_bytes": a.size_bytes, "status": a.status, "created_at": a.created_at.isoformat()} for a in artifacts],
    }), 200


@admin_bp.post("/content/uploads/<int:upload_id>/retry")
@admin_required
def retry_document_processing(upload_id):
    upload = db.session.get(PDFUpload, upload_id)
    if not upload:
        return jsonify({"error": "Upload not found."}), 404
    from app.tasks import process_pdf_upload_task
    job = DocumentProcessingJob.query.filter_by(document_id=upload_id).first()
    if job and job.status == "running":
        return jsonify({"error": "Document is already being processed."}), 409
    if job:
        job.status = "pending"
        job.last_error = None
        db.session.commit()
    else:
        job = DocumentProcessingJob(document_id=upload_id, stage="UPLOADED", status="pending")
        db.session.add(job)
        db.session.commit()
    upload.status = "Processing"
    db.session.commit()
    result = process_pdf_upload_task.delay(upload_id)
    return jsonify({"message": "Document recovery/reprocessing queued.", "task_id": getattr(result, "id", None)}), 202


# ---- Payments that need a human decision --------------------------------------
@admin_bp.get("/payments/review")
@admin_required
def payments_needing_review():
    """Payments where Safaricom reported success but the amount or phone did not match
    what we asked for. Money may have moved, so a person decides."""
    from app.models import Payment
    rows = Payment.query.filter(Payment.status == "review").order_by(Payment.created_at.asc()).limit(200).all()
    users = {u.id: u for u in User.query.filter(User.id.in_([r.user_id for r in rows] or [-1])).all()}
    return jsonify({"payments": [{
        "id": p.id, "user_id": p.user_id, "user_name": users[p.user_id].name if p.user_id in users else None,
        "user_email": users[p.user_id].email if p.user_id in users else None,
        "amount_kes": float(p.amount_kes), "phone_number": p.phone_number, "mpesa_receipt": p.mpesa_receipt,
        "checkout_request_id": p.checkout_request_id, "note": p.result_description,
        "created_at": p.created_at.isoformat() if p.created_at else None,
    } for p in rows]})


@admin_bp.post("/payments/<int:payment_id>/resolve")
@admin_required
def resolve_payment(payment_id):
    """approve = the money really arrived, activate the subscription; reject = it did not."""
    from app.models import Payment, Subscription, SubscriptionPlan
    from app.services.notifications import notify
    from datetime import timedelta
    data = request.get_json(silent=True) or {}
    action = data.get("action")
    if action not in ("approve", "reject"):
        return jsonify({"error": "action must be 'approve' or 'reject'."}), 400
    reason = str(data.get("reason") or "").strip()[:300]
    if action == "reject" and not reason:
        return jsonify({"error": "Please give a reason when rejecting a payment."}), 400
    payment = Payment.query.filter_by(id=payment_id).with_for_update().first()
    if not payment or payment.status != "review":
        return jsonify({"error": "Payment is not awaiting review."}), 404
    sub = db.session.get(Subscription, payment.subscription_id) if payment.subscription_id else None
    if action == "approve":
        plan = db.session.get(SubscriptionPlan, sub.plan_id) if sub else None
        now = utcnow()
        latest = (db.session.query(func.max(Subscription.expires_at))
                  .filter(Subscription.user_id == payment.user_id, Subscription.status == "active",
                          Subscription.id != (sub.id if sub else -1)).scalar())
        start = latest if latest and latest > now else now
        payment.status = "success"
        payment.result_description = f"Approved by {g.current_user.email}. {reason}".strip()[:255]
        if sub:
            sub.status, sub.starts_at = "active", start
            sub.expires_at = start + timedelta(days=plan.duration_days if plan else 30)
        notify(payment.user_id, "Your payment was verified and your subscription is now active.", "subscription")
    else:
        payment.status = "failed"
        payment.result_description = f"Rejected by {g.current_user.email}: {reason}"[:255]
        if sub and sub.status == "pending":
            sub.status = "cancelled"
        notify(payment.user_id, "We could not verify your payment. Please contact support if you were charged.", "subscription")
    db.session.commit()
    log_action(g.current_user, f"payment_{action}", "payment", payment.id, reason or "approved")
    return jsonify({"message": f"Payment {action}d.", "status": payment.status})

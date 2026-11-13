from flask import Blueprint, request, jsonify, g, current_app, send_file
from app.extensions import db, limiter
from app.utils.auth_utils import login_required, admin_required
from app.services.media_service import save_issue_screenshot, private_media_url
from app.services.email_service import send_event_email, queue_email
from app.models import IssueReport, Role, User

issues_bp = Blueprint("issues", __name__)


@issues_bp.post("/api/issues")
@login_required
@limiter.limit("10 per hour")
def create_issue():
    description = (request.form.get("description") or "").strip()
    feature = (request.form.get("affected_feature") or "Other").strip()[:100]
    if not description:
        return jsonify({"error": "Please describe the issue."}), 400
    if len(description) > 5000:
        return jsonify({"error": "Please keep the description under 5000 characters."}), 400
    reference = None
    file = request.files.get("screenshot")
    if file and file.filename:
        try:
            stored = save_issue_screenshot(file, current_app.config["ISSUE_FOLDER"])
            reference = stored.url
        except (ValueError, OSError) as exc:
            current_app.logger.info("Rejected issue screenshot for user %s: %s", g.current_user.id, exc)
            return jsonify({"error": "Could not save the screenshot. Please use a valid JPG, PNG, or WebP image under 5MB."}), 400
    issue = IssueReport(user_id=g.current_user.id, description=description, affected_feature=feature,
                        screenshot_reference=reference)
    db.session.add(issue)
    db.session.commit()
    send_event_email(g.current_user, "issue_submitted", "Issue report received", f"Your StudyPulse issue report #{issue.id} was submitted successfully. We will notify you when its status changes.", event_key=f"issue-submitted-{issue.id}")
    for admin in User.query.filter(User.role.in_([Role.ADMIN, Role.SUPERADMIN]), User.is_active.is_(True), User.email_verified.is_(True)).all():
        body = f"A new StudyPulse issue report #{issue.id} was submitted by {g.current_user.name}. Feature: {feature}."
        from app.services.email_service import _layout, _safe
        # g.current_user.name and feature are user-supplied (set at
        # registration / on this very form) and must be HTML-escaped before
        # being embedded in the admin alert email, exactly like every other
        # template in email_service.py already does.
        html_body = _layout(
            "New issue report",
            f"<p>A new StudyPulse issue report #{issue.id} was submitted by {_safe(g.current_user.name)}. "
            f"Feature: {_safe(feature)}.</p>",
        )
        queue_email(recipient=admin.email, subject=f"New StudyPulse issue report #{issue.id}", html_body=html_body, text_body=body, event_type="issue_admin_alert", event_key=f"issue-admin-{issue.id}-{admin.id}", user_id=admin.id)
    return jsonify({"message": "Issue report submitted.", "issue": issue.as_dict()}), 201


@issues_bp.get("/api/issues/mine")
@login_required
def my_issues():
    rows = IssueReport.query.filter_by(user_id=g.current_user.id).order_by(IssueReport.created_at.desc()).all()
    return jsonify({"issues": [r.as_dict() for r in rows]}), 200


@issues_bp.get("/api/admin/issues")
@admin_required
def admin_issues():
    status = request.args.get("status")
    query = IssueReport.query.order_by(IssueReport.created_at.desc())
    if status:
        query = query.filter_by(status=status)
    return jsonify({"issues": [r.as_dict() for r in query.all()]}), 200


@issues_bp.get("/api/admin/issues/<int:issue_id>/screenshot")
@admin_required
def issue_screenshot(issue_id):
    issue = db.session.get(IssueReport, issue_id)
    if not issue or not issue.screenshot_reference:
        return jsonify({"error": "Screenshot not found."}), 404
    reference = issue.screenshot_reference
    if reference.startswith(("http://", "https://")):
        return jsonify({"error": "Invalid private screenshot reference."}), 404
    if current_app.config.get("STORAGE_BACKEND") in {"s3", "cloudinary"}:
        try:
            return jsonify({"url": private_media_url(reference, resource_type="image")}), 200
        except Exception:
            current_app.logger.exception("Failed to sign issue screenshot %s", issue_id)
            return jsonify({"error": "Screenshot is temporarily unavailable."}), 503
    import os
    if not os.path.exists(reference):
        return jsonify({"error": "Screenshot file is no longer available."}), 404
    return send_file(reference)


@issues_bp.patch("/api/admin/issues/<int:issue_id>")
@admin_required
def update_issue(issue_id):
    issue = db.session.get(IssueReport, issue_id)
    if not issue:
        return jsonify({"error": "Issue report not found."}), 404
    data = request.get_json(silent=True) or {}
    status = data.get("status", issue.status)
    if status not in {"open", "reviewing", "resolved", "dismissed"}:
        return jsonify({"error": "Invalid issue status."}), 400
    previous_status = issue.status
    issue.status = status
    if "admin_notes" in data:
        notes = data.get("admin_notes")
        if notes is not None and (not isinstance(notes, str) or len(notes) > 5000):
            return jsonify({"error": "admin_notes must be text under 5000 characters."}), 400
        issue.admin_notes = notes
    db.session.commit()
    if issue.user and status != previous_status:
        send_event_email(issue.user, "issue_status_changed", "Issue report updated", f"Your StudyPulse issue report #{issue.id} changed from {previous_status} to {status}.", critical=True, event_key=f"issue-status-{issue.id}-{status}")
    return jsonify({"message": "Issue report updated.", "issue": issue.as_dict()}), 200

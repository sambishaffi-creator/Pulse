import os
from app.utils.time_utils import utcnow
from flask import Blueprint, request, jsonify, g, current_app
from app.extensions import db, limiter
from app.models import Topic, Unit, Semester, DocumentUpload, ExtractedContent, Question
from app.utils.auth_utils import login_required, admin_required
from app.utils.validators import allowed_file, sanitize_filename
from app.services import maintenance as maintenance_service
from app.services.entitlements import has_active_access
from app.services.email_service import send_event_email
from app.feature_models import ContentArtifact, ProvenanceRecord, ResourceQuality

pdf_bp = Blueprint("pdf", __name__, url_prefix="/api")


def _get_owned_topic(topic_id):
    return Topic.query.join(Unit).join(Semester).filter(Topic.id == topic_id, Semester.user_id == g.current_user.id).first()


@pdf_bp.get("/topics/<int:topic_id>/uploads")
@login_required
def list_uploads(topic_id):
    topic = _get_owned_topic(topic_id)
    if not topic:
        return jsonify({"error": "Topic not found."}), 404
    return jsonify({"uploads": [u.as_dict() for u in topic.pdf_uploads]}), 200


def upload_safe_name(name):
    return sanitize_filename(name or "")


@pdf_bp.post("/topics/<int:topic_id>/upload")
@login_required
@limiter.limit("40 per hour;120 per day")   # a student may send several files at once (the page uploads them one after another)
def upload_document(topic_id):
    if not maintenance_service.is_feature_enabled("document_uploads_enabled") or not maintenance_service.is_feature_enabled("pdf_uploads_enabled"):
        return jsonify({"error": "Document uploads are temporarily paused. Please try again later."}), 503
    topic = _get_owned_topic(topic_id)
    if not topic:
        return jsonify({"error": "Topic not found."}), 404
    if "file" not in request.files:
        return jsonify({"error": "No file provided."}), 400
    file = request.files["file"]
    if file.filename == "":
        return jsonify({"error": "No file selected."}), 400
    from app.services.security import validate_academic_upload
    ok, upload_error = validate_academic_upload(file, current_app.config["ALLOWED_EXTENSIONS"], current_app.config["MAX_CONTENT_LENGTH"])
    if not ok:
        return jsonify({"error": upload_error}), 400

    if not has_active_access(g.current_user):
        upload_count = DocumentUpload.query.join(Topic).join(Unit).join(Semester).filter(Semester.user_id == g.current_user.id).count()
        if upload_count >= 3:
            return jsonify({"error": "Free accounts are limited to 3 uploaded study documents. Upgrade to unlock more uploads.", "upgrade_required": True}), 402

    # "past_paper" = an old exam paper the student is submitting for the Exam Lab; anything else is ordinary study material.
    kind = "past_paper" if request.form.get("kind") == "past_paper" else "study_document"
    exam_year = None
    year_text = (request.form.get("exam_year") or "").strip()
    if year_text.isdigit() and 1980 <= int(year_text) <= utcnow().year:
        exam_year = int(year_text)

    squeeze = {"original": 0, "stored": 0, "saved_percent": 0.0, "compressed": False}
    from app.services import sandbox
    if sandbox.enabled():
        # The file is opened ONLY inside a locked-down child process: it looks for scripts, macros and embedded programs,
        # refuses them, and shrinks what is left. The web app never parses an upload itself.
        screened = sandbox.screen_upload(file, os.path.splitext(file.filename)[1], compress=current_app.config.get("COMPRESS_UPLOADS", True))
        if not screened["ok"]:
            current_app.logger.warning("[upload] refused %r from user %s: %s", upload_safe_name(file.filename), g.current_user.id, screened["reason"])
            return jsonify({"error": screened["reason"]}), 400
        squeeze = screened["stats"]
    elif current_app.config.get("COMPRESS_UPLOADS", True):
        from app.services.compression import compress_upload
        squeeze = compress_upload(file, os.path.splitext(file.filename)[1])

    from app.services.media_service import save_document
    stored = save_document(file, current_app.config["UPLOAD_FOLDER"])
    upload = DocumentUpload(topic_id=topic.id, file_name=sanitize_filename(file.filename), stored_path=stored.reference, status="Processing")
    db.session.add(upload)
    db.session.flush()
    # V13: register the original as a private provenance-bearing artifact.
    # The original file remains the authoritative source; derived extraction
    # can never overwrite it.
    artifact = ContentArtifact(
        owner_id=g.current_user.id, topic_id=topic.id, document_upload_id=upload.id,
        artifact_type=kind, title=upload.file_name, status="UNVERIFIED",
        visibility="PRIVATE", mime_type=getattr(file, "mimetype", None),
        metadata_json={"original_filename": upload.file_name, "source": "student_upload", "kind": kind, "exam_year": exam_year,
                       "original_bytes": squeeze["original"], "stored_bytes": squeeze["stored"]},
    )
    db.session.add(artifact)
    db.session.flush()
    db.session.add(ProvenanceRecord(
        artifact_id=artifact.id, source_type="student_upload", source_id=upload.id,
        source_locator=upload.stored_path, status="UNVERIFIED", confidence=1.0,
        metadata_json={"original_preserved": True},
    ))
    db.session.add(ResourceQuality(artifact_id=artifact.id))
    db.session.commit()
    # Create the immutable original snapshot before handing the document to
    # the asynchronous pipeline. If the worker/container dies later, the
    # source document is already recoverable. The task repeats this operation
    # idempotently as a safety net.
    try:
        from app.services.backup_service import backup_original_document
        backup_original_document(upload)
    except Exception as exc:
        current_app.logger.exception("[upload] Original backup failed for upload %s: %s", upload.id, exc)
        # Do not discard a successfully uploaded document; the processing
        # task will retry the backup and refuse to silently lose the source.

    if request.form.get("batch") != "1":   # a batch of files would otherwise send one email each
        send_event_email(
            g.current_user, "upload_received", "Study material uploaded",
            f"Your study material '{upload.file_name}' was uploaded successfully and is now being processed.",
            event_key=f"upload-received-{upload.id}",
        )

    from app.tasks import process_pdf_upload_task
    if current_app.config.get("PROCESS_UPLOADS_IN_BACKGROUND") and current_app.config.get("CELERY_TASK_ALWAYS_EAGER", True):
        from app.services.background import start_upload_processing
        start_upload_processing(current_app._get_current_object(), upload.id)
        db.session.refresh(upload)
        return jsonify({
            "message": "Upload received. Your notes are being processed; questions will appear in a few minutes.",
            "upload": upload.as_dict(), "questions_generated": 0, "processing": True, "compression": squeeze, "kind": kind,
        }), 202
    result = process_pdf_upload_task.delay(upload.id)
    is_eager = current_app.config.get("CELERY_TASK_ALWAYS_EAGER", True)
    db.session.refresh(upload)
    if is_eager:
        task_result = result.result if hasattr(result, "result") else result
        return jsonify({
            "message": task_result.get("message", "Notes processed.") if isinstance(task_result, dict) else "Notes processed.",
            "upload": upload.as_dict(),
            "questions_generated": task_result.get("questions_generated", 0) if isinstance(task_result, dict) else 0,
            "compression": squeeze, "kind": kind,
        }), 201
    return jsonify({
        "message": "Your document has been uploaded and is being processed. Questions will appear when ready.",
        "upload": upload.as_dict(), "questions_generated": 0, "compression": squeeze, "kind": kind,
    }), 202


@pdf_bp.get("/topics/<int:topic_id>/questions/summary")
@login_required
def question_summary(topic_id):
    topic = _get_owned_topic(topic_id)
    if not topic:
        return jsonify({"error": "Topic not found."}), 404
    counts = {}
    for q in topic.questions:
        counts[q.question_type] = counts.get(q.question_type, 0) + 1
    return jsonify({"total": len(topic.questions), "by_type": counts}), 200


@pdf_bp.get("/topics/<int:topic_id>/questions")
@admin_required
def view_questions(topic_id):
    topic = db.session.get(Topic, topic_id)
    if not topic:
        return jsonify({"error": "Topic not found."}), 404
    questions = sorted(topic.questions, key=lambda q: q.quality_score or 0, reverse=True)
    return jsonify({"questions": [q.as_dict() for q in questions]}), 200

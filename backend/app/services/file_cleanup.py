"""Delete stored files when the database rows that own them are deleted.

Deleting a document, topic, unit, semester or user (or an admin removing content)
used to remove only the database row and leave the uploaded file behind - in local
disk, S3 or Cloudinary. Here the rows being deleted queue their file references on
the session, and the files are removed only AFTER the transaction commits, so a
rollback can never destroy a file whose row still exists.
"""
import logging
import os

from flask import current_app, has_app_context
from sqlalchemy import delete, event, select
from sqlalchemy.orm import Session, object_session

from app.models import DocumentBackupArtifact, DocumentProcessingJob, IssueReport, PDFUpload, ReportLog

log = logging.getLogger(__name__)
_KEY = "files_to_delete"


def _queue(target, reference, kind):
    session = object_session(target)
    if session is not None and reference:
        session.info.setdefault(_KEY, []).append((str(reference), kind))


def _local_roots():
    roots = []
    for key in ("UPLOAD_FOLDER", "AVATAR_FOLDER", "ISSUE_FOLDER", "BACKUP_FOLDER"):
        value = current_app.config.get(key)
        if value:
            roots.append(os.path.realpath(value))
    return roots


def delete_reference(reference, kind="document"):
    """Best-effort removal of one stored object. Never raises; returns True if removed."""
    from app.services import media_service
    try:
        if not reference or media_service.is_remote_url(reference):
            return False                       # a plain URL is not something we own
        backend = media_service._backend()
        if reference.startswith(media_service.S3_REPORT_PREFIX):
            _s3_delete(reference[len(media_service.S3_REPORT_PREFIX):])
            return True
        if os.path.isabs(reference) or os.path.exists(reference):
            real = os.path.realpath(reference)
            if not any(real == r or real.startswith(r + os.sep) for r in _local_roots()):
                log.warning("[cleanup] refusing to delete %s: outside the storage folders", reference)
                return False
            if os.path.isfile(real):
                os.remove(real)
                return True
            return False
        if backend == "s3":
            _s3_delete(reference)
            return True
        if backend == "cloudinary":
            import cloudinary
            import cloudinary.uploader
            cloudinary.config(cloud_name=current_app.config["CLOUDINARY_CLOUD_NAME"], api_key=current_app.config["CLOUDINARY_API_KEY"],
                              api_secret=current_app.config["CLOUDINARY_API_SECRET"], secure=True)
            resource_type = "raw" if kind == "document" else "image"
            cloudinary.uploader.destroy(reference, resource_type=resource_type, type="authenticated", invalidate=True)
            return True
    except Exception:  # noqa: BLE001 - cleanup must never break the request that triggered it
        log.exception("[cleanup] could not delete stored file %s", reference)
    return False


def _s3_delete(key):
    from app.services import media_service
    media_service._s3_client().delete_object(Bucket=current_app.config["S3_BUCKET"], Key=key)


def register():
    @event.listens_for(PDFUpload, "before_delete")
    def _upload_deleted(mapper, connection, target):
        _queue(target, target.stored_path, "document")
        for ref, in connection.execute(select(DocumentBackupArtifact.storage_reference).where(DocumentBackupArtifact.document_id == target.id)):
            _queue(target, ref, "document")
        # Child rows have no ON DELETE rule; remove them with the upload.
        connection.execute(delete(DocumentBackupArtifact).where(DocumentBackupArtifact.document_id == target.id))
        connection.execute(delete(DocumentProcessingJob).where(DocumentProcessingJob.document_id == target.id))

    @event.listens_for(IssueReport, "after_delete")
    def _issue_deleted(mapper, connection, target):
        _queue(target, target.screenshot_reference, "image")

    @event.listens_for(ReportLog, "after_delete")
    def _report_deleted(mapper, connection, target):
        _queue(target, target.file_path, "document")

    @event.listens_for(Session, "after_commit")
    def _purge(session):
        pending = session.info.pop(_KEY, None)
        if pending and has_app_context():
            for reference, kind in pending:
                delete_reference(reference, kind)

    @event.listens_for(Session, "after_rollback")
    def _forget(session):
        session.info.pop(_KEY, None)

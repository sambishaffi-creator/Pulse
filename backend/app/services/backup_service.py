"""Durable backup/checkpoint helpers for StudyPulse.

Backups are deliberately separate from the live upload path.  A document's
original bytes, extraction output, structure and question candidates can be
snapshotted independently, and every artifact is hashed for restore/verify
operations.  S3-compatible object storage is supported for off-site copies;
local backups are used as a safe development fallback.
"""
import hashlib
import json
import os
import shutil
import tempfile
from datetime import datetime
from app.utils.time_utils import utcnow

from flask import current_app

from app.extensions import db
from app.models import DocumentBackupArtifact


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _backup_root() -> str:
    return current_app.config.get("BACKUP_FOLDER") or os.path.join(current_app.config["UPLOAD_FOLDER"], "_backups")


def _atomic_write(path: str, data: bytes) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".backup-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _s3_client():
    from app.services.media_service import _s3_client as client_factory
    return client_factory()


def _offsite_enabled() -> bool:
    return bool(current_app.config.get("BACKUP_S3_BUCKET") or (
        current_app.config.get("BACKUP_USE_PRIMARY_S3") and current_app.config.get("S3_BUCKET")
    ))


def _upload_offsite(key: str, data: bytes) -> str:
    import io
    bucket = current_app.config.get("BACKUP_S3_BUCKET") or current_app.config.get("S3_BUCKET")
    client = _s3_client()
    client.upload_fileobj(io.BytesIO(data), bucket, key, ExtraArgs={"ServerSideEncryption": current_app.config.get("BACKUP_S3_SSE", "AES256")})
    return f"s3://{bucket}/{key}"


def snapshot_artifact(document_id: int, artifact_type: str, data: bytes, extension: str, metadata=None):
    digest = sha256_bytes(data)
    existing = DocumentBackupArtifact.query.filter_by(document_id=document_id, artifact_type=artifact_type, sha256=digest).first()
    if existing:
        existing.status = "verified"
        existing.verified_at = utcnow()
        db.session.commit()
        return existing

    last = DocumentBackupArtifact.query.filter_by(document_id=document_id, artifact_type=artifact_type).order_by(DocumentBackupArtifact.version.desc()).first()
    version = (last.version + 1) if last else 1
    safe_ext = extension if extension.startswith(".") else ("." + extension if extension else "")
    filename = f"{artifact_type}-v{version}{safe_ext}"
    local_path = os.path.join(_backup_root(), "documents", str(document_id), filename)
    _atomic_write(local_path, data)
    reference = local_path

    if _offsite_enabled():
        key = f"{current_app.config.get('BACKUP_S3_PREFIX', 'studypulse-backups')}/documents/{document_id}/{filename}"
        reference = _upload_offsite(key, data)

    artifact = DocumentBackupArtifact(
        document_id=document_id,
        artifact_type=artifact_type,
        version=version,
        storage_reference=reference,
        sha256=digest,
        size_bytes=len(data),
        status="verified",
        artifact_metadata=metadata or {},
        verified_at=utcnow(),
    )
    db.session.add(artifact)
    db.session.commit()
    return artifact


def snapshot_text(document_id: int, artifact_type: str, text: str, metadata=None):
    return snapshot_artifact(document_id, artifact_type, text.encode("utf-8"), ".txt", metadata)


def _json_default(obj):
    """Let json.dumps write Python sets (the document readers return `bold_terms` as a set).

    A set becomes a sorted list, which is also what json.loads gives back when the snapshot is
    read again, so the first run and a resumed run see the same shape of data.
    """
    if isinstance(obj, (set, frozenset)):
        return sorted(obj, key=lambda item: (str(type(item)), str(item)))
    raise TypeError(f"Object of type {obj.__class__.__name__} is not JSON serializable")


def snapshot_json(document_id: int, artifact_type: str, value, metadata=None):
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                         default=_json_default).encode("utf-8")
    return snapshot_artifact(document_id, artifact_type, payload, ".json", metadata)


def backup_original_document(upload):
    from app.services.media_service import read_pdf_bytes
    raw = read_pdf_bytes(upload.stored_path)
    return snapshot_artifact(
        upload.id, "original", raw,
        os.path.splitext(upload.file_name)[1].lower() or ".bin",
        {"file_name": upload.file_name, "storage_backend": current_app.config.get("STORAGE_BACKEND", "local")},
    )


def verify_artifact(artifact: DocumentBackupArtifact) -> bool:
    if artifact.storage_reference.startswith("s3://"):
        bucket, key = artifact.storage_reference[5:].split("/", 1)
        obj = _s3_client().get_object(Bucket=bucket, Key=key)
        digest = hashlib.sha256(obj["Body"].read()).hexdigest()
    else:
        with open(artifact.storage_reference, "rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
    ok = digest == artifact.sha256
    artifact.status = "verified" if ok else "corrupt"
    artifact.verified_at = utcnow() if ok else None
    db.session.commit()
    return ok


def read_artifact(artifact: DocumentBackupArtifact) -> bytes:
    if artifact.storage_reference.startswith("s3://"):
        bucket, key = artifact.storage_reference[5:].split("/", 1)
        return _s3_client().get_object(Bucket=bucket, Key=key)["Body"].read()
    with open(artifact.storage_reference, "rb") as f:
        return f.read()


def latest_artifact(document_id: int, artifact_type: str):
    return DocumentBackupArtifact.query.filter_by(document_id=document_id, artifact_type=artifact_type).order_by(DocumentBackupArtifact.version.desc()).first()

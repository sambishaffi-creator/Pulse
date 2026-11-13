"""
Unified media storage service.

Backs both PDF note uploads and avatar uploads with one of three storage
backends, selected via STORAGE_BACKEND:

  "local" (default) - saves to disk under UPLOAD_FOLDER/AVATAR_FOLDER, as
      the original MVP did. Zero configuration, but doesn't survive a
      container being recreated and doesn't work once you run more than
      one backend instance (each instance only sees its own local disk).

  "cloudinary" - uploads to Cloudinary (cloudinary.com), a media-focused
      CDN/object-storage service with a generous free tier. Good fit for
      avatar images specifically (Cloudinary's free tier is aimed at
      exactly this kind of image hosting) and works fine for PDFs too.

  "s3" - uploads to any S3-compatible object storage: AWS S3, DigitalOcean
      Spaces, Backblaze B2, Cloudflare R2, etc (anything speaking the S3
      API - set S3_ENDPOINT_URL for non-AWS providers). This is the
      standard "real" production choice once running multiple backend
      instances, since local disk can no longer be shared between them.

Every function returns a StoredFile(reference, url) - `reference` is what
gets saved in the database (a local path, a Cloudinary public_id, or an S3
key) and `url` is what the frontend can load directly. Local-backend URLs
are served by the existing avatars.py/reports.py routes; Cloudinary/S3 URLs
are the CDN URL returned directly by the provider.
"""
import os
import uuid
import logging
import io
from dataclasses import dataclass
from flask import current_app

logger = logging.getLogger(__name__)


@dataclass
class StoredFile:
    reference: str  # what to store in the DB (path, public_id, or S3 key)
    url: str        # what the frontend can load directly


def _backend() -> str:
    return (current_app.config.get("STORAGE_BACKEND") or "local").lower()


# ---------------------------------------------------------------------------
# PDF note uploads
# ---------------------------------------------------------------------------

def save_pdf(file_storage, local_folder: str) -> StoredFile:
    backend = _backend()
    if backend == "cloudinary":
        return _save_to_cloudinary(file_storage, resource_type="raw", folder="studypulse/pdfs", private=True)
    if backend == "s3":
        return _save_to_s3(file_storage, prefix="pdfs", private=True)
    return _save_locally(file_storage, local_folder)



def save_document(file_storage, local_folder: str) -> StoredFile:
    """Generic document-upload name; save_pdf remains for compatibility."""
    return save_pdf(file_storage, local_folder)

def _save_locally(file_storage, folder: str) -> StoredFile:
    os.makedirs(folder, exist_ok=True)
    ext = os.path.splitext(file_storage.filename)[1].lower()
    safe_name = f"{uuid.uuid4().hex}{ext}"
    path = os.path.join(folder, safe_name)
    file_storage.save(path)
    return StoredFile(reference=path, url=path)


def _save_to_cloudinary(file_storage, resource_type: str, folder: str, private: bool = False) -> StoredFile:
    import cloudinary
    import cloudinary.uploader

    cloudinary.config(
        cloud_name=current_app.config["CLOUDINARY_CLOUD_NAME"],
        api_key=current_app.config["CLOUDINARY_API_KEY"],
        api_secret=current_app.config["CLOUDINARY_API_SECRET"],
        secure=True,
    )
    result = cloudinary.uploader.upload(
        file_storage,
        resource_type=resource_type,
        folder=folder,
        public_id=uuid.uuid4().hex,
        overwrite=False,
        type="authenticated" if private else "upload",
    )
    return StoredFile(reference=result["public_id"], url="" if private else result["secure_url"])


def _save_to_s3(file_storage, prefix: str, private: bool = False) -> StoredFile:
    import boto3

    ext = os.path.splitext(file_storage.filename)[1].lower()
    key = f"{prefix}/{uuid.uuid4().hex}{ext}"
    client = _s3_client()
    client.upload_fileobj(file_storage, current_app.config["S3_BUCKET"], key)
    url = "" if private else _s3_public_url(key)
    return StoredFile(reference=key, url=url)


def _s3_client():
    import boto3
    kwargs = {
        "aws_access_key_id": current_app.config["S3_ACCESS_KEY_ID"],
        "aws_secret_access_key": current_app.config["S3_SECRET_ACCESS_KEY"],
        "region_name": current_app.config["S3_REGION"],
    }
    if current_app.config.get("S3_ENDPOINT_URL"):
        kwargs["endpoint_url"] = current_app.config["S3_ENDPOINT_URL"]
    return boto3.client("s3", **kwargs)


def _s3_public_url(key: str) -> str:
    endpoint = current_app.config.get("S3_ENDPOINT_URL")
    bucket = current_app.config["S3_BUCKET"]
    if endpoint:
        return f"{endpoint.rstrip('/')}/{bucket}/{key}"
    region = current_app.config["S3_REGION"]
    return f"https://{bucket}.s3.{region}.amazonaws.com/{key}"


def read_pdf_bytes(reference: str) -> bytes:
    """Reads back a stored PDF's raw bytes regardless of backend, so
    extraction code (which needs a local file path or file-like object)
    can work uniformly. For 'local' this is just a direct file read; for
    Cloudinary/S3 this downloads the file into memory first."""
    backend = _backend()
    if backend == "cloudinary":
        import requests
        import cloudinary
        import cloudinary.utils
        cloudinary.config(
            cloud_name=current_app.config["CLOUDINARY_CLOUD_NAME"],
            api_key=current_app.config["CLOUDINARY_API_KEY"],
            api_secret=current_app.config["CLOUDINARY_API_SECRET"],
        )
        url, _ = cloudinary.utils.cloudinary_url(reference, resource_type="raw", type="authenticated", sign_url=True, secure=True)
        resp = requests.get(url, timeout=30)
        resp.raise_for_status()
        return resp.content
    if backend == "s3":
        client = _s3_client()
        obj = client.get_object(Bucket=current_app.config["S3_BUCKET"], Key=reference)
        return obj["Body"].read()
    with open(reference, "rb") as f:
        return f.read()


def private_media_url(reference: str, resource_type: str = "image") -> str:
    """Return a short-lived signed URL for an authenticated media object."""
    backend = _backend()
    if backend == "cloudinary":
        import cloudinary
        import cloudinary.utils
        cloudinary.config(
            cloud_name=current_app.config["CLOUDINARY_CLOUD_NAME"],
            api_key=current_app.config["CLOUDINARY_API_KEY"],
            api_secret=current_app.config["CLOUDINARY_API_SECRET"],
            secure=True,
        )
        url, _ = cloudinary.utils.cloudinary_url(reference, resource_type=resource_type, type="authenticated", sign_url=True, secure=True)
        return url
    if backend == "s3":
        return _s3_client().generate_presigned_url(
            "get_object",
            Params={"Bucket": current_app.config["S3_BUCKET"], "Key": reference},
            ExpiresIn=300,
        )
    return ""


# ---------------------------------------------------------------------------
# Avatar uploads
# ---------------------------------------------------------------------------

def save_avatar_file(processed_image_path: str) -> StoredFile:
    """Takes a path to an already-processed (cropped/resized) local JPEG
    (see avatar_service.save_avatar, which always writes locally first
    since Pillow needs a real file/stream to process) and, if a cloud
    backend is configured, uploads it there instead of leaving it on local
    disk - then removes the local temp copy."""
    backend = _backend()
    if backend == "local":
        return StoredFile(reference=os.path.basename(processed_image_path), url=processed_image_path)

    with open(processed_image_path, "rb") as f:
        if backend == "cloudinary":
            import cloudinary
            import cloudinary.uploader
            cloudinary.config(
                cloud_name=current_app.config["CLOUDINARY_CLOUD_NAME"],
                api_key=current_app.config["CLOUDINARY_API_KEY"],
                api_secret=current_app.config["CLOUDINARY_API_SECRET"],
                secure=True,
            )
            result = cloudinary.uploader.upload(f, folder="studypulse/avatars", public_id=uuid.uuid4().hex)
            stored = StoredFile(reference=result["secure_url"], url=result["secure_url"])
        elif backend == "s3":
            key = f"avatars/{uuid.uuid4().hex}.jpg"
            _s3_client().upload_fileobj(f, current_app.config["S3_BUCKET"], key)
            stored = StoredFile(reference=_s3_public_url(key), url=_s3_public_url(key))
        else:
            stored = StoredFile(reference=os.path.basename(processed_image_path), url=processed_image_path)

    try:
        os.remove(processed_image_path)
    except OSError:
        pass
    return stored


def is_remote_url(reference: str) -> bool:
    """Cloudinary/S3 avatar references are stored as full URLs; local ones
    are just a filename. This tells the frontend-facing serialiser
    (User.to_dict) which form it's looking at."""
    return bool(reference) and reference.startswith(("http://", "https://"))


def save_issue_screenshot(file_storage, local_folder: str) -> StoredFile:
    """Validate and re-encode support screenshots to remove active content/metadata."""
    from PIL import Image, UnidentifiedImageError

    stream = file_storage.stream
    try:
        stream.seek(0, os.SEEK_END)
        size = stream.tell()
        stream.seek(0)
        if size <= 0 or size > current_app.config.get("ISSUE_MAX_CONTENT_LENGTH", 5 * 1024 * 1024):
            raise ValueError("Screenshot is empty or too large.")
        img = Image.open(stream)
        img.verify()
        stream.seek(0)
        img = Image.open(stream)
        if (img.format or "").upper() not in {"JPEG", "PNG", "WEBP"}:
            raise ValueError("Only JPG, PNG, and WebP screenshots are supported.")
        if img.width > 5000 or img.height > 5000:
            raise ValueError("Screenshot dimensions are too large.")
        img = img.convert("RGB")
        normalized = io.BytesIO()
        img.save(normalized, format="PNG", optimize=True)
        normalized.seek(0)
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ValueError(str(exc) or "Invalid screenshot.")

    class _Upload:
        filename = "screenshot.png"
        stream = normalized

    backend = _backend()
    if backend == "cloudinary":
        return _save_to_cloudinary(_Upload(), resource_type="image", folder="studypulse/issues", private=True)
    if backend == "s3":
        return _save_to_s3(_Upload(), prefix="issues", private=True)
    return _save_locally(_Upload(), local_folder)


# ---------------------------------------------------------------------------
# Generated reports (PDF/CSV)
# ---------------------------------------------------------------------------
S3_REPORT_PREFIX = "s3:"


def store_report(local_path: str) -> str:
    """Move a freshly generated report to durable storage when S3 is configured.

    Returns the reference to keep in the database: the local path (unchanged) for
    the local/Cloudinary backends, or "s3:<key>" once uploaded privately to S3.
    The local copy is removed after a successful upload, so reports survive the
    container being replaced and work with more than one backend instance.
    """
    if _backend() != "s3":
        return local_path
    ext = os.path.splitext(local_path)[1].lower()
    key = f"reports/{uuid.uuid4().hex}{ext}"
    with open(local_path, "rb") as fh:
        _s3_client().upload_fileobj(fh, current_app.config["S3_BUCKET"], key, ExtraArgs={"ServerSideEncryption": "AES256"})
    os.remove(local_path)
    return S3_REPORT_PREFIX + key


def is_stored_remotely(reference: str) -> bool:
    return bool(reference) and reference.startswith(S3_REPORT_PREFIX)


def read_report_bytes(reference: str) -> bytes:
    key = reference[len(S3_REPORT_PREFIX):]
    obj = _s3_client().get_object(Bucket=current_app.config["S3_BUCKET"], Key=key)
    return obj["Body"].read()

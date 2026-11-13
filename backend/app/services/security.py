"""Central security controls for StudyPulse.

This module keeps browser-session security, CSRF protection, upload validation,
and production configuration checks in one place. It is intentionally boring:
security-sensitive behavior should be easy to audit and hard to accidentally
bypass.
"""
import base64
import hashlib
import hmac
import io
import os
import secrets
import zipfile
from urllib.parse import urlparse

from flask import current_app, request

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
ACCESS_COOKIE = "sp_access"
CSRF_COOKIE = "sp_csrf"


def _cookie_secure() -> bool:
    return bool(current_app.config.get("SESSION_COOKIE_SECURE", not current_app.config.get("DEBUG", False)))


def set_auth_cookies(response, token: str):
    response.set_cookie(
        ACCESS_COOKIE,
        token,
        max_age=int(current_app.config["JWT_ACCESS_TOKEN_EXPIRES"].total_seconds()),
        httponly=True,
        secure=_cookie_secure(),
        samesite=current_app.config.get("SESSION_COOKIE_SAMESITE", "Lax"),
        path="/",
    )
    csrf = csrf_token_for(token)
    response.set_cookie(
        CSRF_COOKIE,
        csrf,
        max_age=int(current_app.config["JWT_ACCESS_TOKEN_EXPIRES"].total_seconds()),
        httponly=False,
        secure=_cookie_secure(),
        samesite=current_app.config.get("SESSION_COOKIE_SAMESITE", "Lax"),
        path="/",
    )
    return response


def clear_auth_cookies(response):
    response.delete_cookie(ACCESS_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")
    return response


def csrf_valid() -> bool:
    """Double-submit CSRF check for cookie-authenticated unsafe requests."""
    if request.method in SAFE_METHODS:
        return True
    cookie = request.cookies.get(CSRF_COOKIE)
    header = request.headers.get("X-CSRF-Token")
    if not (cookie and header and hmac.compare_digest(cookie, header)):
        return False
    # The token must also be the one derived from THIS session's access token, so
    # a cookie planted by another site/subdomain (which cannot compute the HMAC)
    # is rejected even if it matches the attacker's header.
    session_token = request.cookies.get(ACCESS_COOKIE)
    return bool(session_token and hmac.compare_digest(header, csrf_token_for(session_token)))


def csrf_token_for(access_token: str) -> str:
    key = str(current_app.config["JWT_SECRET_KEY"]).encode("utf-8")
    digest = hmac.new(key, b"csrf:" + access_token.encode("utf-8"), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def require_csrf():
    if request.method in SAFE_METHODS:
        return None
    if not csrf_valid():
        from flask import jsonify
        return jsonify({"error": "CSRF validation failed."}), 403
    return None


def hash_reset_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def validate_academic_upload(file_storage, allowed_extensions, max_bytes: int):
    """Validate extension, size, signature and ZIP container safety.

    Returns (ok, message). The upload stream is rewound before returning.
    """
    filename = (file_storage.filename or "").strip()
    if not filename or "." not in filename:
        return False, "A valid file name is required."
    ext = filename.rsplit(".", 1)[1].lower()
    if ext not in allowed_extensions:
        return False, "Unsupported academic document format."

    stream = file_storage.stream
    try:
        stream.seek(0, os.SEEK_END)
        size = stream.tell()
        stream.seek(0)
    except (OSError, ValueError):
        return False, "Could not inspect the uploaded file."
    if size <= 0:
        return False, "The uploaded file is empty."
    if size > max_bytes:
        return False, "The uploaded file is too large."

    head = stream.read(16)
    stream.seek(0)

    if ext == "pdf":
        if not head.startswith(b"%PDF-"):
            return False, "The file does not appear to be a valid PDF."
    elif ext in {"docx", "pptx"}:
        if not head.startswith(b"PK"):
            return False, "The file does not appear to be a valid Office document."
        try:
            with zipfile.ZipFile(stream) as zf:
                infos = zf.infolist()
                if len(infos) > 1500:
                    return False, "The Office document contains too many internal files."
                total_uncompressed = sum(max(0, i.file_size) for i in infos)
                if total_uncompressed > 100 * 1024 * 1024:
                    return False, "The Office document expands beyond the safe processing limit."
                if any(i.file_size > 50 * 1024 * 1024 for i in infos):
                    return False, "The Office document contains an oversized internal file."
        except (zipfile.BadZipFile, OSError, ValueError):
            return False, "The Office document is corrupt or invalid."
    elif ext in {"doc", "ppt", "xls"}:
        if head[:8] != b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
            return False, "The file does not appear to be a valid legacy Office document."
    elif ext in {"xlsx", "ods", "odt", "epub"}:
        if not head.startswith(b"PK"):
            return False, "The file does not appear to be a valid packaged document."
        try:
            with zipfile.ZipFile(stream) as zf:
                infos = zf.infolist()
                if len(infos) > 3000:
                    return False, "The packaged document contains too many internal files."
                total_uncompressed = sum(max(0, i.file_size) for i in infos)
                if total_uncompressed > 150 * 1024 * 1024:
                    return False, "The document expands beyond the safe processing limit."
                if any(i.file_size > 75 * 1024 * 1024 for i in infos):
                    return False, "The document contains an oversized internal file."
        except (zipfile.BadZipFile, OSError, ValueError):
            return False, "The packaged document is corrupt or invalid."
    elif ext in {"html", "htm", "md", "markdown", "rtf", "csv"}:
        sample = stream.read(min(size, 128 * 1024))
        stream.seek(0)
        if b"\x00" in sample:
            return False, "The text document contains binary data and was rejected."
    elif ext in {"jpg", "jpeg", "png"}:
        # Verify the image container and dimensions with Pillow. This blocks
        # extension spoofing and catches malformed images before OCR.
        try:
            from PIL import Image, UnidentifiedImageError
            Image.MAX_IMAGE_PIXELS = 20_000_000
            image = Image.open(stream)
            image.verify()
            stream.seek(0)
            image = Image.open(stream)
            if image.width < 20 or image.height < 20:
                return False, "The image is too small to be useful study material."
            expected = {"jpg": {"JPEG"}, "jpeg": {"JPEG"}, "png": {"PNG"}}[ext]
            if image.format not in expected:
                return False, "The image format does not match its file extension."
        except Exception:
            return False, "The image is corrupt or invalid."
        finally:
            stream.seek(0)
    elif ext == "txt":
        sample = stream.read(min(size, 64 * 1024))
        stream.seek(0)
        if b"\x00" in sample:
            return False, "The TXT upload contains binary data and was rejected."
        try:
            sample.decode("utf-8")
        except UnicodeDecodeError:
            try:
                sample.decode("utf-16")
            except UnicodeDecodeError:
                return False, "The TXT file encoding is not supported."

    # The zip checks above (docx, pptx, xlsx, ods, odt, epub) leave the stream near its end.
    # Without this rewind the file is saved from that position and the stored copy is damaged.
    try:
        stream.seek(0)
    except (OSError, ValueError):
        return False, "Could not inspect the uploaded file."
    return True, ""


def is_safe_public_url(value: str) -> bool:
    try:
        parsed = urlparse(value)
        return parsed.scheme == "https" and bool(parsed.netloc)
    except Exception:
        return False


def validate_production_config(app):
    """Fail closed when production is missing a security-critical secret."""
    if app.config.get("TESTING") or app.config.get("DEBUG"):
        return

    required = {
        "SECRET_KEY": app.config.get("SECRET_KEY"),
        "JWT_SECRET_KEY": app.config.get("JWT_SECRET_KEY"),
        "SUPERADMIN_EMAIL": app.config.get("SUPERADMIN_EMAIL"),
        "SUPERADMIN_PASSWORD": app.config.get("SUPERADMIN_PASSWORD"),
        "FRONTEND_URL": app.config.get("FRONTEND_URL"),
    }
    missing = [k for k, v in required.items() if not v]
    if missing:
        raise RuntimeError("Production security configuration is incomplete: " + ", ".join(missing))

    if len(str(app.config["SECRET_KEY"])) < 32 or len(str(app.config["JWT_SECRET_KEY"])) < 32:
        raise RuntimeError("SECRET_KEY and JWT_SECRET_KEY must each be at least 32 characters in production.")
    if app.config["SECRET_KEY"] == app.config["JWT_SECRET_KEY"]:
        raise RuntimeError("SECRET_KEY and JWT_SECRET_KEY must be different in production.")
    if len(str(app.config["SUPERADMIN_PASSWORD"])) < 12:
        raise RuntimeError("SUPERADMIN_PASSWORD must be at least 12 characters in production.")

    # Payments: a configured Daraja account without a strong callback secret would
    # reject every Safaricom callback, so no payment would ever activate.
    if app.config.get("DARAJA_CONSUMER_KEY") and len(str(app.config.get("DARAJA_CALLBACK_SECRET") or "")) < 24:
        raise RuntimeError("DARAJA_CALLBACK_SECRET must be set to a random string of at least 24 characters "
                           "when Daraja (M-Pesa) is configured.")

    frontend = str(app.config["FRONTEND_URL"])
    if not is_safe_public_url(frontend):
        raise RuntimeError("FRONTEND_URL must be an HTTPS URL in production.")

    origins = [o.strip() for o in app.config.get("CORS_ORIGINS", []) if o.strip()]
    if not origins or "*" in origins:
        raise RuntimeError("CORS_ORIGINS must contain explicit production origins; wildcard CORS is forbidden.")
    if any(o.startswith("http://localhost") or o.startswith("http://127.0.0.1") for o in origins):
        raise RuntimeError("Localhost CORS origins are not permitted in production.")

    if not app.config.get("SESSION_COOKIE_SECURE"):
        raise RuntimeError("SESSION_COOKIE_SECURE=true is required in production.")
    if app.config.get("RATELIMIT_STORAGE_URI", "memory://").startswith("memory://"):
        if not app.config.get("ALLOW_MEMORY_RATELIMIT"):
            raise RuntimeError("Production rate limiting must use shared Redis-backed storage, not memory://. "
                               "(Running exactly ONE process? Set ALLOW_MEMORY_RATELIMIT=true to accept in-memory limits.)")
        app.logger.warning("[config] Rate limits are kept in memory: they reset on every restart and are only "
                           "correct while exactly one app process runs.")
    if app.config.get("STORAGE_BACKEND", "local") == "local":
        if not app.config.get("ALLOW_LOCAL_STORAGE"):
            raise RuntimeError("Production academic media storage must be private object storage (s3 or cloudinary), not local disk. "
                               "(Only demoing? Set ALLOW_LOCAL_STORAGE=true to accept that uploads vanish on restart.)")
        app.logger.warning("[config] Uploads are stored on local disk. On hosts like Render the disk is wiped on every "
                           "restart, so uploaded files WILL be lost. Use s3 or cloudinary for anything real.")
    if len(str(app.config.get("DARAJA_CALLBACK_SECRET", ""))) < 32:
        raise RuntimeError("DARAJA_CALLBACK_SECRET must be at least 32 random characters in production.")

    if app.config.get("EMAIL_REQUIRED_IN_PRODUCTION", True):
        provider = app.config.get("EMAIL_PROVIDER", "smtp").lower()
        if provider == "brevo_api":
            if not app.config.get("BREVO_API_KEY") or not app.config.get("BREVO_SENDER_EMAIL"):
                raise RuntimeError("Transactional email is required in production: set BREVO_API_KEY and BREVO_SENDER_EMAIL.")
        elif provider == "smtp":
            if not app.config.get("MAIL_USERNAME") or not app.config.get("MAIL_PASSWORD") or not app.config.get("MAIL_DEFAULT_SENDER"):
                raise RuntimeError("Transactional email is required in production: set MAIL_USERNAME, MAIL_PASSWORD and MAIL_DEFAULT_SENDER.")
        else:
            raise RuntimeError("EMAIL_PROVIDER must be 'brevo_api' or 'smtp'.")
        if not (5 <= int(app.config.get("EMAIL_OTP_TTL_MINUTES", 10)) <= 15):
            raise RuntimeError("EMAIL_OTP_TTL_MINUTES must be between 5 and 15 minutes.")
        if int(app.config.get("EMAIL_OTP_MAX_ATTEMPTS", 5)) < 3:
            raise RuntimeError("EMAIL_OTP_MAX_ATTEMPTS must be at least 3.")

    if app.config.get("SESSION_COOKIE_SAMESITE") == "None" and not app.config.get("SESSION_COOKIE_SECURE"):
        raise RuntimeError("SameSite=None cookies require Secure cookies in production.")

    # The AI gateway API key is sent as a bearer token; never over plain HTTP.
    ai_base = str(app.config.get("AI_BASE_URL") or "")
    if app.config.get("AI_API_KEY") and ai_base and not ai_base.lower().startswith("https://"):
        raise RuntimeError("AI_BASE_URL must be an HTTPS URL in production when AI_API_KEY is set.")
    for n in (1, 2):
        base = str(app.config.get(f"AI_FALLBACK_{n}_BASE_URL") or "")
        if app.config.get(f"AI_FALLBACK_{n}_API_KEY") and base and not base.lower().startswith("https://"):
            raise RuntimeError(f"AI_FALLBACK_{n}_BASE_URL must be an HTTPS URL in production when its API key is set.")

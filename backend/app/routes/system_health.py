"""
System Health page (Admin / Super Administrator).

Gives a quick, at-a-glance operational view: is the database reachable,
how full is the uploads disk, how long has the process been running, is
email actually configured (vs. silently running in demo mode), and what
security features are currently active. This is intentionally lightweight
(no external monitoring stack required) - see the scaling report for how
to layer proper monitoring (Sentry, uptime checks, etc.) on top of this at
real production scale.
"""
import os
import shutil
import time
from datetime import datetime, timedelta
from app.utils.time_utils import utcnow
from flask import Blueprint, jsonify, current_app
from sqlalchemy import text
from app.extensions import db
from app.models import User, Semester, Unit, Topic, Question, QuizSession, DocumentUpload, AuditLog
from app.utils.auth_utils import admin_required
from app.services.mail_service import is_configured as email_is_configured

system_health_bp = Blueprint("system_health", __name__, url_prefix="/api/admin/system-health")

# Recorded once, the moment this module is first imported (i.e. when the
# Flask process starts), so uptime is measured from actual process start.
_PROCESS_STARTED_AT = time.time()


def _check_database():
    try:
        started = time.time()
        db.session.execute(text("SELECT 1"))
        latency_ms = round((time.time() - started) * 1000, 1)
        return {"status": "ok", "latency_ms": latency_ms}
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "error": str(exc)[:200]}


def _folder_size_mb(folder: str) -> float:
    total = 0
    if os.path.isdir(folder):
        for root, _dirs, files in os.walk(folder):
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(root, f))
                except OSError:
                    pass
    return round(total / (1024 * 1024), 2)


def _disk_usage(folder: str):
    try:
        usage = shutil.disk_usage(folder if os.path.isdir(folder) else os.path.dirname(folder) or ".")
        return {
            "total_gb": round(usage.total / (1024 ** 3), 1),
            "used_gb": round(usage.used / (1024 ** 3), 1),
            "free_gb": round(usage.free / (1024 ** 3), 1),
            "used_percent": round((usage.used / usage.total) * 100, 1) if usage.total else 0,
        }
    except Exception:  # noqa: BLE001
        return None


@system_health_bp.get("")
@admin_required
def system_health():
    db_check = _check_database()
    uptime_seconds = int(time.time() - _PROCESS_STARTED_AT)

    uploads_folder = current_app.config["UPLOAD_FOLDER"]
    avatar_folder = current_app.config["AVATAR_FOLDER"]

    recent_audit = (
        AuditLog.query.order_by(AuditLog.created_at.desc()).limit(5).all()
        if db_check["status"] == "ok" else []
    )

    counts = {}
    if db_check["status"] == "ok":
        counts = {
            "total_users": User.query.count(),
            "active_users": User.query.filter_by(is_active=True).count(),
            "total_semesters": Semester.query.count(),
            "total_units": Unit.query.count(),
            "total_topics": Topic.query.count(),
            "total_questions": Question.query.count(),
            "total_quiz_sessions": QuizSession.query.count(),
            "total_document_uploads": DocumentUpload.query.count(),
            "total_pdf_uploads": DocumentUpload.query.count(),  # legacy API field
        }

    return jsonify({
        "database": db_check,
        "uptime_seconds": uptime_seconds,
        "uptime_human": str(timedelta(seconds=uptime_seconds)),
        "counts": counts,
        "storage": {
            "uploads_folder_mb": _folder_size_mb(uploads_folder),
            "avatars_folder_mb": _folder_size_mb(avatar_folder),
            "disk": _disk_usage(uploads_folder),
        },
        "configuration": {
            "email_configured": email_is_configured(),
            "email_provider": current_app.config.get("EMAIL_PROVIDER", "smtp"),
            "geo_restriction_mode": current_app.config.get("GEO_RESTRICTION_MODE", "off"),
            "vpn_check_enabled": current_app.config.get("VPN_CHECK_ENABLED", False),
            "rate_limit_storage": __import__("re").sub(r"://[^@/]*@", "://***@", str(current_app.config.get("RATELIMIT_STORAGE_URI", "memory://"))),
        },
        "recent_admin_actions": [a.as_dict() for a in recent_audit],
        "checked_at": utcnow().isoformat(),
    }), 200

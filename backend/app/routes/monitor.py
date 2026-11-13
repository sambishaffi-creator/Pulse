"""
Super Administrator Monitor (superadmin-only, distinct from the shared
Admin/Super Admin System Health page in system_health.py - this one is
scoped specifically to the Super Administrator per the feature request,
and goes deeper: live per-endpoint API stats, server resource usage via
psutil, and a real "who's active right now" list).
"""
import os
import shutil
import time
from datetime import datetime, timedelta
from app.utils.time_utils import utcnow
import psutil
from flask import Blueprint, jsonify, current_app
from sqlalchemy import text
from app.extensions import db
from app.models import User
from app.utils.auth_utils import superadmin_required
from app.services.activity_tracker import get_api_stats, get_server_uptime_seconds

monitor_bp = Blueprint("monitor", __name__, url_prefix="/api/superadmin/monitor")

_PROCESS = psutil.Process(os.getpid())


@monitor_bp.get("/apis")
@superadmin_required
def monitor_apis():
    return jsonify({
        "endpoints": get_api_stats(),
        "uptime_seconds": get_server_uptime_seconds(),
    }), 200


@monitor_bp.get("/storage")
@superadmin_required
def monitor_storage():
    def folder_size_mb(folder):
        total = 0
        if os.path.isdir(folder):
            for root, _dirs, files in os.walk(folder):
                for f in files:
                    try:
                        total += os.path.getsize(os.path.join(root, f))
                    except OSError:
                        pass
        return round(total / (1024 * 1024), 2)

    uploads_folder = current_app.config["UPLOAD_FOLDER"]
    avatar_folder = current_app.config["AVATAR_FOLDER"]

    disk = None
    try:
        usage = shutil.disk_usage(uploads_folder if os.path.isdir(uploads_folder) else ".")
        disk = {
            "total_gb": round(usage.total / (1024 ** 3), 1),
            "used_gb": round(usage.used / (1024 ** 3), 1),
            "free_gb": round(usage.free / (1024 ** 3), 1),
            "used_percent": round((usage.used / usage.total) * 100, 1) if usage.total else 0,
        }
    except Exception:  # noqa: BLE001
        pass

    return jsonify({
        "backend": current_app.config.get("STORAGE_BACKEND", "local"),
        "uploads_folder_mb": folder_size_mb(uploads_folder),
        "avatars_folder_mb": folder_size_mb(avatar_folder),
        "disk": disk,
    }), 200


@monitor_bp.get("/server")
@superadmin_required
def monitor_server():
    db_status = "ok"
    db_latency_ms = None
    try:
        started = time.time()
        db.session.execute(text("SELECT 1"))
        db_latency_ms = round((time.time() - started) * 1000, 1)
    except Exception as exc:  # noqa: BLE001
        db_status = f"error: {str(exc)[:150]}"

    try:
        cpu_percent = psutil.cpu_percent(interval=0.2)
        system_memory = psutil.virtual_memory()
        process_memory_mb = round(_PROCESS.memory_info().rss / (1024 * 1024), 1)
    except Exception:  # noqa: BLE001
        cpu_percent = None
        system_memory = None
        process_memory_mb = None

    return jsonify({
        "uptime_seconds": get_server_uptime_seconds(),
        "database": {"status": db_status, "latency_ms": db_latency_ms},
        "cpu_percent": cpu_percent,
        "system_memory_percent": system_memory.percent if system_memory else None,
        "system_memory_total_gb": round(system_memory.total / (1024 ** 3), 1) if system_memory else None,
        "process_memory_mb": process_memory_mb,
        "worker_pid": os.getpid(),
        "celery_mode": "eager (synchronous, no broker configured)" if current_app.config.get("CELERY_TASK_ALWAYS_EAGER") else "async (broker configured)",
    }), 200


@monitor_bp.get("/active-users")
@superadmin_required
def monitor_active_users():
    """'Active' = seen within the last 15 minutes, ranked most-recent
    first, with a rough 'activity timer' (how long ago) computed
    server-side so the frontend doesn't need its own clock-skew-prone
    relative-time logic."""
    cutoff = utcnow() - timedelta(minutes=15)
    active = (
        User.query.filter(User.last_seen.isnot(None), User.last_seen >= cutoff)
        .order_by(User.last_seen.desc())
        .all()
    )
    now = utcnow()
    rows = []
    for u in active:
        seconds_ago = int((now - u.last_seen).total_seconds())
        rows.append({
            "id": u.id,
            "name": u.name,
            "email": u.email,
            "role": u.role,
            "last_activity_path": u.last_activity_path,
            "seconds_since_active": seconds_ago,
        })
    return jsonify({"active_users": rows, "count": len(rows)}), 200

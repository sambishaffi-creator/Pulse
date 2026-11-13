"""
Feeds the Super Administrator Monitor page (app/routes/monitor.py):
  - "Active users": who has made a request recently, and what they were
    last doing.
  - "APIs": request counts and average latency per endpoint, so the
    Super Administrator can see which parts of the system are getting hit
    hardest, without needing a separate APM product for a small deployment.

Both are intentionally lightweight:
  - User activity is only written to the database at most once every 30
    seconds per user (throttled via an in-memory timestamp cache), so an
    active user doesn't generate a database write on every single request.
  - API call counters are kept purely in memory (a plain dict), not the
    database, since they're a live operational snapshot, not something
    that needs to survive a restart or be queried historically. At real
    production scale with more than one backend instance, this in-memory
    approach would need to move to Redis (same caveat as the rate limiter
    and Celery broker) so counts aggregate across instances - noted here
    for when that becomes relevant.
"""
import time
import threading
from datetime import datetime
from app.utils.time_utils import utcnow
from app.extensions import db
from flask import request, g

_last_write_cache = {}  # user_id -> last DB-write timestamp (epoch seconds)
_WRITE_THROTTLE_SECONDS = 30

_api_stats_lock = threading.Lock()
_api_stats = {}  # "METHOD path" -> {"count": int, "total_ms": float, "errors": int}
_SERVER_STARTED_AT = time.time()
_MAX_STAT_KEYS = 1000


def track_activity():
    """before_request hook. Decodes the JWT itself (best-effort, never
    raises) since login_required hasn't run yet for most routes at this
    point in the request lifecycle."""
    from app.utils.auth_utils import decode_token
    g._request_start_time = time.time()
    from app.services.security import ACCESS_COOKIE
    token = request.cookies.get(ACCESS_COOKIE)
    auth_header = request.headers.get("Authorization", "")
    if not token and auth_header.startswith("Bearer "):
        token = auth_header.split(" ", 1)[1].strip()
    if not token:
        return None
    try:
        payload = decode_token(token)
        user_id = payload.get("sub")
    except Exception:  # noqa: BLE001
        return None
    if not user_id:
        return None

    now = time.time()
    last_write = _last_write_cache.get(user_id, 0)
    if now - last_write < _WRITE_THROTTLE_SECONDS:
        return None
    _last_write_cache[user_id] = now

    try:
        from app.models import User
        user = db.session.get(User, user_id)
        if user:
            user.last_seen = utcnow()
            user.last_activity_path = f"{request.method} {request.path}"
            db.session.commit()
    except Exception:  # noqa: BLE001 - activity tracking must never break a real request
        pass
    return None


def track_response_metrics(response):
    """after_request hook - records request count/latency/error-rate per
    endpoint in memory."""
    try:
        elapsed_ms = (time.time() - getattr(g, "_request_start_time", time.time())) * 1000
    except Exception:  # noqa: BLE001
        elapsed_ms = 0

    # Unmatched URLs (404s) share one bucket; keying on the raw path let anyone
    # grow this dict without bound by requesting random URLs.
    key = f"{request.method} {request.url_rule.rule}" if request.url_rule else "UNMATCHED"
    with _api_stats_lock:
        if key not in _api_stats and len(_api_stats) >= _MAX_STAT_KEYS:
            return response
        entry = _api_stats.setdefault(key, {"count": 0, "total_ms": 0.0, "errors": 0})
        entry["count"] += 1
        entry["total_ms"] += elapsed_ms
        if response.status_code >= 500:
            entry["errors"] += 1
    return response


def get_api_stats():
    with _api_stats_lock:
        rows = []
        for endpoint, stats in _api_stats.items():
            avg_ms = round(stats["total_ms"] / stats["count"], 1) if stats["count"] else 0
            rows.append({
                "endpoint": endpoint,
                "request_count": stats["count"],
                "avg_latency_ms": avg_ms,
                "error_count": stats["errors"],
            })
    rows.sort(key=lambda r: r["request_count"], reverse=True)
    return rows


def get_server_uptime_seconds() -> int:
    return int(time.time() - _SERVER_STARTED_AT)

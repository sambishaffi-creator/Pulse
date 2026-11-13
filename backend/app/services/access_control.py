"""
Two before_request hooks registered in app/__init__.py:

  enforce_ip_ban - blocks any request from a manually-banned IP address
      (Super Administrator's IP Ban List), independent of and in addition
      to the country/VPN geo-restriction in geo_restriction.py.

  enforce_maintenance_mode - implements the "switch the system off/on"
      kill-switch (see app/services/maintenance.py for why this is a
      maintenance/read-only mode rather than literally powering off
      PostgreSQL). The Super Administrator is always exempt, so the panel
      used to turn maintenance mode back off never locks itself out.
"""
from flask import request, jsonify, g
from app.extensions import db
from app.services import maintenance as maintenance_service

EXEMPT_PATH_PREFIXES = ("/api/health", "/api/auth/login", "/api/auth/me", "/api/payments/callback", "/api/internal/cron")


def _client_ip() -> str:
    # X-Forwarded-For is only trusted after ProxyFix has been explicitly
    # configured with TRUST_PROXY_HOPS. Otherwise request.remote_addr is the
    # actual peer and cannot be spoofed by a normal client.
    return request.remote_addr or ""


def enforce_ip_ban():
    if request.method == "OPTIONS":
        return None
    from app.models import IPBan  # local import to avoid a circular import at module load time
    ip = _client_ip()
    if not ip:
        return None
    if IPBan.query.filter_by(ip_address=ip).first():
        return jsonify({"error": "Access from this address has been blocked."}), 403
    return None


def _is_superadmin_request() -> bool:
    """Best-effort check for whether this request is from the Super
    Administrator, used only to exempt them from maintenance mode. Doesn't
    fail the request if the token is missing/invalid - that's
    login_required's job; this just decides whether maintenance mode
    applies, so any error here should just mean "not exempt", not a crash."""
    from app.utils.auth_utils import decode_token
    from app.models import User, Role
    from app.services.security import ACCESS_COOKIE
    token = request.cookies.get(ACCESS_COOKIE)
    auth_header = request.headers.get("Authorization", "")
    if not token and auth_header.startswith("Bearer "):
        token = auth_header.split(" ", 1)[1].strip()
    if not token:
        return False
    try:
        payload = decode_token(token)
        user = db.session.get(User, int(payload.get("sub")))
        return bool(user and user.role == Role.SUPERADMIN)
    except Exception:  # noqa: BLE001
        return False


def enforce_maintenance_mode():
    if request.method == "OPTIONS" or any(request.path.startswith(p) for p in EXEMPT_PATH_PREFIXES):
        return None
    # Super Admin routes and login always work, so the Super Administrator
    # can both diagnose and lift maintenance mode without being locked out
    # by their own switch.
    if request.path.startswith(("/api/superadmin", "/api/admin")):
        return None
    # Only the API is locked. The web app's own files (pages, scripts, images) must still load, otherwise
    # students would see a raw JSON error instead of the application's maintenance notice.
    if not request.path.startswith("/api/"):
        return None

    state = maintenance_service.get_state()
    level = state["level"]
    if level == "off":
        return None

    if _is_superadmin_request():
        return None

    message = state.get("message") or "The system is temporarily unavailable for maintenance. Please try again shortly."

    if level == "full":
        return jsonify({"error": message, "maintenance": True}), 503

    if level == "read_only" and request.method not in ("GET", "HEAD", "OPTIONS"):
        return jsonify({"error": message, "maintenance": True}), 503

    return None

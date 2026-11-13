"""
Authentication and authorisation helpers.

Security notes (see SDS Section 15 / FR-AUTH requirements):
- Passwords are always hashed with bcrypt (salted, adaptive cost factor).
  Plaintext passwords are never stored or logged (FR-AUTH-03).
- Session tokens are signed JWTs carrying the user's id and role, so every
  protected endpoint can verify identity and role without a DB round trip
  (FR-AUTH-04). We still re-check `is_active` against the DB on each request
  so a deactivated account is locked out immediately even if its token has
  not expired yet.
- Generic error messages are used on login failure so the API never reveals
  whether the email or the password was the incorrect part (FR-AUTH-05).
"""
import bcrypt
import jwt
import secrets
from datetime import datetime, timedelta
from app.utils.time_utils import utcnow
from app.extensions import db
from functools import wraps
from flask import request, jsonify, current_app, g

from app.models import User, Role
from app.services.security import ACCESS_COOKIE, require_csrf


def hash_password(plain_password: str) -> str:
    salt = bcrypt.gensalt(rounds=current_app.config.get("BCRYPT_ROUNDS", 12))
    return bcrypt.hashpw(plain_password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), password_hash.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def issue_token(user: User) -> str:
    payload = {
        # RFC 7519 requires "sub" to be a StringOrURI. PyJWT 2.7 didn't
        # enforce this on decode, but 2.10+ raises InvalidSubjectError if
        # "sub" isn't a string - user.id is an int, so this must be
        # stringified here. decode_token()'s caller already does
        # int(payload["sub"]) to convert it back.
        "sub": str(user.id),
        "role": user.role,
        "email": user.email,
        "tv": user.token_version,
        "iat": utcnow(),
        "exp": utcnow() + current_app.config["JWT_ACCESS_TOKEN_EXPIRES"],
        "jti": secrets.token_urlsafe(16),
    }
    _record_session(user, payload)
    return jwt.encode(payload, current_app.config["JWT_SECRET_KEY"], algorithm="HS256")


MAX_ACTIVE_SESSIONS = 20


def _record_session(user, payload):
    """Remember this sign-in so it can be listed and revoked individually."""
    from flask import request, has_request_context
    from app.models import UserSession
    now = utcnow()
    agent = (request.headers.get("User-Agent", "") if has_request_context() else "")[:255]
    ip = (request.remote_addr or "")[:45] if has_request_context() else None
    db.session.add(UserSession(id=payload["jti"], user_id=user.id, created_at=now, last_seen=now,
                               expires_at=payload["exp"], user_agent=agent or None, ip=ip))
    db.session.flush()
    active = (UserSession.query.filter(UserSession.user_id == user.id, UserSession.revoked_at.is_(None),
                                       UserSession.expires_at > now).order_by(UserSession.created_at.desc()).all())
    for stale in active[MAX_ACTIVE_SESSIONS:]:       # keep the newest N; the oldest are signed out
        stale.revoked_at = now
    db.session.commit()


def decode_token(token: str):
    return jwt.decode(token, current_app.config["JWT_SECRET_KEY"], algorithms=["HS256"])


def generate_reset_token() -> str:
    return secrets.token_urlsafe(32)


def _extract_token_from_header():
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        return auth_header.split(" ", 1)[1].strip()
    return request.cookies.get(ACCESS_COOKIE)


def login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        token = _extract_token_from_header()
        if not token:
            return jsonify({"error": "Authentication required."}), 401
        try:
            payload = decode_token(token)
        except jwt.ExpiredSignatureError:
            return jsonify({"error": "Session expired. Please log in again."}), 401
        except jwt.InvalidTokenError:
            return jsonify({"error": "Invalid session token."}), 401

        # CSRF protection is required only when the browser sends the
        # HttpOnly cookie. Header-based bearer clients are not exposed to
        # browser CSRF because a cross-site page cannot add their header.
        if request.cookies.get(ACCESS_COOKIE) == token:
            csrf_error = require_csrf()
            if csrf_error:
                return csrf_error
        try:
            user_id = int(payload["sub"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"error": "Invalid session token."}), 401
        user = db.session.get(User, user_id)
        if not user or not user.is_active:
            return jsonify({"error": "Account is inactive or no longer exists."}), 401
        if not getattr(user, "email_verified", False):
            return jsonify({
                "error": "Email verification is required before accessing StudyPulse.",
                "email_verification_required": True,
                "email": user.email,
            }), 403

        # A stateless JWT can't normally be revoked before it expires. This
        # is what makes the Super Administrator's "Force Logout" feature
        # possible: bumping token_version on the User row instantly
        # invalidates every token issued before that bump, since they all
        # carry the OLD version number and will fail this check on their
        # very next request.
        if payload.get("tv", 0) != user.token_version:
            return jsonify({"error": "Your session has been revoked. Please log in again."}), 401

        # Per-device revocation. Tokens issued before sessions existed have no row and
        # stay valid until they expire (or until token_version is bumped).
        jti = payload.get("jti")
        g.current_jti = jti
        if jti:
            from app.models import UserSession
            session_row = db.session.get(UserSession, jti)
            if session_row is not None:
                if session_row.revoked_at is not None:
                    return jsonify({"error": "This device was signed out. Please log in again."}), 401
                now = utcnow()
                if (now - session_row.last_seen).total_seconds() > 300:     # at most one write per 5 minutes
                    session_row.last_seen = now
                    db.session.commit()

        g.current_user = user
        return f(*args, **kwargs)

    return wrapper


def roles_required(*roles):
    def decorator(f):
        @wraps(f)
        @login_required
        def wrapper(*args, **kwargs):
            if g.current_user.role not in roles:
                return jsonify({"error": "You do not have permission to perform this action."}), 403
            return f(*args, **kwargs)

        return wrapper

    return decorator


def admin_required(f):
    return roles_required(Role.ADMIN, Role.SUPERADMIN)(f)


def superadmin_required(f):
    return roles_required(Role.SUPERADMIN)(f)

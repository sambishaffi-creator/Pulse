from datetime import datetime, timedelta
from app.utils.time_utils import utcnow
import hashlib
import hmac
from flask import Blueprint, request, jsonify, current_app, g
from app.services import throttle
from app.extensions import db
from app.models import User, Role, EmailVerificationChallenge, UserSession
from app.services.notifications import notify
from app.services.email_service import (
    generate_verification_otp, send_verification_otp, send_verification_confirmation,
    send_registration_admin_alert, send_account_event, send_event_email,
)
from app.utils.auth_utils import (
    hash_password, verify_password, issue_token, login_required,
    generate_reset_token,
)
from app.utils.validators import is_valid_email, is_valid_password
from app.services.audit import log_action
from app.services.mail_service import send_password_reset_email
from app.services import maintenance as maintenance_service
from app.extensions import limiter
from app.services.security import set_auth_cookies, clear_auth_cookies, hash_reset_token

auth_bp = Blueprint("auth", __name__, url_prefix="/api/auth")


def _verification_response(email, message):
    return {"message": message, "verification_required": True, "email": email}


def _send_new_verification(user):
    now = utcnow()
    latest = (EmailVerificationChallenge.query.filter_by(user_id=user.id)
              .order_by(EmailVerificationChallenge.created_at.desc()).first())
    cooldown = current_app.config.get("EMAIL_OTP_RESEND_COOLDOWN_SECONDS", 60)
    if latest and latest.created_at and (now - latest.created_at).total_seconds() < cooldown and latest.consumed_at is None:
        remaining = max(1, cooldown - int((now - latest.created_at).total_seconds()))
        return False, f"Please wait about {remaining} second(s) before requesting another code."

    otp, challenge = generate_verification_otp(user)
    sent = send_verification_otp(user, otp, challenge.id)
    if not sent:
        return False, "We could not send the verification email right now. Please try again shortly."
    return True, "A new verification code has been sent to your email."


@auth_bp.post("/register")
@limiter.limit("5 per minute;30 per hour")
def register():
    if not maintenance_service.is_feature_enabled("registration_enabled"):
        return jsonify({"error": "New registrations are temporarily paused. Please try again later."}), 503

    data = request.get_json(silent=True) or {}
    raw_name = data.get("name")
    name = raw_name.strip() if isinstance(raw_name, str) else ""
    email = str(data.get("email") or "").strip().lower()[:254]
    password = data.get("password") if isinstance(data.get("password"), str) else ""

    if not name or len(name) < 2 or len(name) > 100:
        return jsonify({"error": "Please provide your full name (2-100 characters)."}), 400
    if not is_valid_email(email):
        return jsonify({"error": "Please provide a valid email address."}), 400
    ok, msg = is_valid_password(password)
    if not ok:
        return jsonify({"error": msg}), 400

    existing = User.query.filter_by(email=email).first()
    if existing:
        # Respond exactly as for a new account so this endpoint cannot be used to
        # find out who is registered. The address's owner is told by email instead.
        hash_password(password)  # keep timing comparable with the new-account path
        if throttle.record("register-existing", email, "3 per hour"):
            if existing.email_verified and existing.is_active:
                send_account_event(existing, "register_attempt", "Someone tried to register with your email",
                                   "If this was you, sign in or use 'Forgot password'. If not, you can ignore "
                                   "this message - your account has not been changed.",
                                   critical=True, event_key=f"register-attempt-{existing.id}-{int(utcnow().timestamp() // 3600)}")
            elif not existing.email_verified:
                _send_new_verification(existing)
        return jsonify(_verification_response(email, "Account created. Check your email for the verification code.")), 201

    user = User(
        name=name,
        email=email,
        password_hash=hash_password(password),
        role=Role.STUDENT,
        email_verified=False,
    )
    db.session.add(user)
    db.session.commit()

    _send_new_verification(user)
    log_action(user, "register", "user", user.id)
    for admin in User.query.filter(User.role.in_([Role.ADMIN, Role.SUPERADMIN]), User.is_active.is_(True)).all():
        notify(admin.id, f"New StudyPulse student registration: {user.name} ({user.email}).", "account")

    # The response must not depend on whether the email could be delivered, or the
    # "delivery issue" variant would reveal which addresses are new. A user who does
    # not receive a code can use "resend" on the verification page.
    return jsonify(_verification_response(email, "Account created. Check your email for the verification code.")), 201


@auth_bp.post("/verify-email")
@limiter.limit("10 per 10 minutes")
def verify_email():
    data = request.get_json(silent=True) or {}
    email = str(data.get("email") or "").strip().lower()[:254]
    otp = str(data.get("otp") or "").strip()
    if not is_valid_email(email) or not otp.isdigit() or len(otp) != 6:
        return jsonify({"error": "Enter a valid email address and six-digit verification code."}), 400

    user = User.query.filter_by(email=email).first()
    if not user:
        return jsonify({"error": "The verification details are invalid or expired."}), 400
    if user.email_verified:
        return jsonify({"message": "This email is already verified. You can sign in now.", "verified": True}), 200

    challenge = (EmailVerificationChallenge.query
                 .filter_by(user_id=user.id, consumed_at=None)
                 .order_by(EmailVerificationChallenge.created_at.desc()).first())
    if not challenge or challenge.expires_at <= utcnow():
        return jsonify({"error": "That verification code has expired. Request a new code."}), 400

    max_attempts = current_app.config.get("EMAIL_OTP_MAX_ATTEMPTS", 5)
    if challenge.attempts >= max_attempts:
        return jsonify({"error": "Too many incorrect attempts. Request a new verification code."}), 429

    challenge.attempts += 1
    digest = hashlib.sha256(otp.encode("utf-8")).hexdigest()
    if not hmac.compare_digest(digest, challenge.otp_hash):
        db.session.commit()
        return jsonify({"error": "The verification code is incorrect."}), 400

    now = utcnow()
    challenge.consumed_at = now
    user.email_verified = True
    user.email_verified_at = now
    db.session.commit()
    log_action(user, "email_verified", "user", user.id)
    send_verification_confirmation(user)
    return jsonify({"message": "Email verified successfully. You can now sign in.", "verified": True}), 200


@auth_bp.post("/resend-verification")
@limiter.limit("5 per hour")
def resend_verification():
    data = request.get_json(silent=True) or {}
    email = str(data.get("email") or "").strip().lower()[:254]
    # The body is identical for unknown, already-verified, throttled and sent cases (nobody can probe for accounts).
    # `retry_after` is the same fixed cooldown for everyone, so the page can show an honest countdown instead of
    # offering a button that the server would silently ignore.
    cooldown = int(current_app.config.get("EMAIL_OTP_RESEND_COOLDOWN_SECONDS", 60))
    body = {"message": "If that account exists and is not verified, a new code will be sent.", "retry_after": cooldown}
    if not is_valid_email(email):
        return jsonify(body), 200
    user = User.query.filter_by(email=email).first()
    if not user or user.email_verified or not user.is_active:
        return jsonify(body), 200
    if throttle.record("resend-verification", email, "5 per hour"):
        _send_new_verification(user)
    return jsonify(body), 200


def _signed_in_from_before(email, ip):
    """True if this address completed a sign-in to this account within the last 30 days."""
    if not email or not ip:
        return False
    user = User.query.filter_by(email=email).first()
    if not user:
        return False
    since = utcnow() - timedelta(days=30)
    return UserSession.query.filter(UserSession.user_id == user.id, UserSession.ip == ip, UserSession.created_at >= since).first() is not None


@auth_bp.post("/login")
@limiter.limit("10 per minute;100 per hour")
def login():
    data = request.get_json(silent=True) or {}
    email = str(data.get("email") or "").strip().lower()[:254]
    password = data.get("password") if isinstance(data.get("password"), str) else ""

    # Failures are throttled per (account, client address) so one attacker cannot
    # lock the real owner out, plus a looser per-account cap against distributed
    # guessing. The same 429 is returned whether or not the account exists.
    attempts = current_app.config["MAX_LOGIN_ATTEMPTS"]
    window = current_app.config["LOGIN_LOCKOUT_MINUTES"]
    ip = request.remote_addr or ""
    pair_key, pair_rule = f"{email}|{ip}", f"{attempts} per {window} minutes"
    account_rule = f"{attempts * 6} per 60 minutes"
    pair_blocked = throttle.is_blocked("login-pair", pair_key, pair_rule)
    account_blocked = throttle.is_blocked("login-account", email, account_rule)
    if account_blocked and not pair_blocked and _signed_in_from_before(email, ip):
        # The wide cap exists to stop guessing spread over many addresses. It must not lock out the real owner,
        # who is signing in from a place that already worked (their own 5-attempt limit still applies).
        account_blocked = False
    if pair_blocked or account_blocked:
        return jsonify({"error": "Too many sign-in attempts. Please wait a few minutes, or reset your password."}), 429

    generic_error = {"error": "Invalid email or password."}

    user = User.query.filter_by(email=email).first()
    if not user or not verify_password(password, user.password_hash if user else _dummy_hash()):
        throttle.record("login-pair", pair_key, pair_rule)
        throttle.record("login-account", email, account_rule)
        return jsonify(generic_error), 401

    # Only someone who knows the password learns about account state.
    if not user.is_active:
        return jsonify({"error": "This account has been deactivated. Contact an administrator."}), 403

    if not user.email_verified:
        return jsonify({
            "error": "Email not verified. Please verify your email address using the OTP sent to your email before logging in.",
            "email_verification_required": True,
            "email": user.email,
        }), 403

    throttle.clear("login-pair", pair_key, pair_rule)
    user.failed_login_attempts = 0
    user.locked_until = None
    user.last_login = utcnow()
    db.session.commit()

    token = issue_token(user)
    response = jsonify({"user": user.to_dict()})
    set_auth_cookies(response, token)
    return response, 200


_DUMMY_HASH = None


def _dummy_hash():
    """A real bcrypt hash to verify against when the account does not exist, so
    unknown and known emails take the same time to reject."""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password("not-a-real-password-0")
    return _DUMMY_HASH


@auth_bp.post("/logout")
@login_required
def logout():
    """Sign out THIS device only. (Use /logout-all to end every session.)"""
    from app.models import UserSession
    row = db.session.get(UserSession, getattr(g, "current_jti", None) or "")
    if row is not None and row.user_id == g.current_user.id:
        row.revoked_at = utcnow()
    else:
        g.current_user.token_version += 1       # a token from before per-device sessions: fall back to revoking all
    db.session.commit()
    log_action(g.current_user, "logout", "user", g.current_user.id)
    response = jsonify({"message": "Logged out."})
    clear_auth_cookies(response)
    return response, 200


@auth_bp.post("/logout-all")
@login_required
def logout_all():
    """Sign out every device, including this one."""
    from app.models import UserSession
    g.current_user.token_version += 1
    UserSession.query.filter(UserSession.user_id == g.current_user.id, UserSession.revoked_at.is_(None)).update({"revoked_at": utcnow()})
    db.session.commit()
    log_action(g.current_user, "logout_all", "user", g.current_user.id)
    response = jsonify({"message": "Signed out of all devices."})
    clear_auth_cookies(response)
    return response, 200


@auth_bp.post("/reset-password/request")
@limiter.limit("5 per minute;20 per hour")
def request_reset():
    data = request.get_json(silent=True) or {}
    email = str(data.get("email") or "").strip().lower()[:254]
    user = User.query.filter_by(email=email).first()
    generic_response = {"message": "If that email is registered, a password reset link has been sent."}
    if not user:
        return jsonify(generic_response), 200

    token = generate_reset_token()
    user.reset_token = hash_reset_token(token)
    user.reset_token_expires = utcnow() + current_app.config["JWT_RESET_TOKEN_EXPIRES"]
    db.session.commit()

    # Same response whether or not the address exists or the mail succeeded,
    # so this endpoint cannot be used to discover registered emails.
    if throttle.record("reset-request", email, "5 per hour"):
        send_password_reset_email(user.email, user.name, token)
    return jsonify(generic_response), 200


@auth_bp.post("/reset-password/confirm")
@limiter.limit("10 per hour")
def confirm_reset():
    data = request.get_json(silent=True) or {}
    token = data.get("token")
    new_password = data.get("password") or ""

    ok, msg = is_valid_password(new_password)
    if not ok:
        return jsonify({"error": msg}), 400

    if not token or not isinstance(token, str) or len(token) > 256:
        return jsonify({"error": "This reset link is invalid or has expired."}), 400
    user = User.query.filter_by(reset_token=hash_reset_token(token)).first()
    if not user or not user.reset_token_expires or user.reset_token_expires < utcnow():
        return jsonify({"error": "This reset link is invalid or has expired."}), 400

    user.password_hash = hash_password(new_password)
    user.reset_token = None
    user.reset_token_expires = None
    user.failed_login_attempts = 0
    user.locked_until = None
    user.token_version += 1
    from app.models import UserSession
    UserSession.query.filter(UserSession.user_id == user.id, UserSession.revoked_at.is_(None)).update({"revoked_at": utcnow()})
    db.session.commit()
    log_action(user, "password_reset", "user", user.id)
    send_account_event(user, "password_reset", "Password reset completed", "Your StudyPulse password was successfully reset. If you did not do this, contact support immediately.", critical=True, event_key=f"password-reset-{user.id}-{int(utcnow().timestamp())}")
    return jsonify({"message": "Password updated successfully. Please log in."}), 200


@auth_bp.get("/me")
@login_required
def me():
    return jsonify({"user": g.current_user.to_dict()}), 200

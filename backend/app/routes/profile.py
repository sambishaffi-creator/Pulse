import os
from datetime import datetime
from app.utils.time_utils import utcnow
from flask import Blueprint, request, jsonify, g, current_app
from app.extensions import db, limiter
from app.utils.auth_utils import login_required, hash_password, verify_password
from app.utils.validators import is_valid_password
from app.services.avatar_service import save_avatar, delete_avatar, InvalidImageError
from app.services import media_service
from app.services.email_service import send_account_event

profile_bp = Blueprint("profile", __name__, url_prefix="/api/profile")


@profile_bp.get("")
@login_required
def get_profile():
    return jsonify({"user": g.current_user.to_dict()}), 200


@profile_bp.put("")
@login_required
def update_profile():
    data = request.get_json(silent=True) or {}
    user = g.current_user

    if "name" in data:
        if not isinstance(data["name"], str):
            return jsonify({"error": "Name must be text."}), 400
        new_name = data["name"].strip()
        if new_name:
            if not 2 <= len(new_name) <= 100:
                return jsonify({"error": "Name must be between 2 and 100 characters."}), 400
            user.name = new_name

    if "study_hours_per_day" in data:
        try:
            hours = float(data["study_hours_per_day"])
            if 0 < hours <= 16:
                user.study_hours_per_day = hours
            else:
                return jsonify({"error": "Study hours per day must be between 0 and 16."}), 400
        except (TypeError, ValueError):
            return jsonify({"error": "Study hours per day must be a number."}), 400

    if "notifications_enabled" in data:
        user.notifications_enabled = bool(data["notifications_enabled"])

    if "study_timer_enabled" in data:
        user.study_timer_enabled = bool(data["study_timer_enabled"])

    if "max_study_session_minutes" in data:
        try:
            maximum = int(data["max_study_session_minutes"])
            if 20 <= maximum <= 180:
                user.max_study_session_minutes = maximum
            else:
                return jsonify({"error": "Maximum study session length must be between 20 and 180 minutes."}), 400
        except (TypeError, ValueError):
            return jsonify({"error": "Maximum study session length must be a whole number."}), 400

    prefs = data.get("email_preferences") if isinstance(data.get("email_preferences"), dict) else {}
    pref_fields = {
        "study_reminders": "email_study_reminders",
        "quiz_reminders": "email_quiz_reminders",
        "promotional": "email_promotional",
        "product_announcements": "email_product_announcements",
        "progress_summaries": "email_progress_summaries",
    }
    for key, field in pref_fields.items():
        if key in prefs:
            setattr(user, field, bool(prefs[key]))

    db.session.commit()
    return jsonify({"message": "Profile updated.", "user": user.to_dict()}), 200


@profile_bp.post("/avatar")
@login_required
def upload_avatar():
    user = g.current_user
    if "file" not in request.files:
        return jsonify({"error": "No image file provided."}), 400
    file = request.files["file"]
    if file.filename == "":
        return jsonify({"error": "No file selected."}), 400

    old_is_remote = media_service.is_remote_url(user.profile_picture)

    try:
        # avatar_service always processes (crop/resize) into a local file
        # first, since Pillow needs a real file/stream - old_filename is
        # only passed for cleanup when the previous avatar was ALSO local
        # (a remote/cloud URL can't be removed with os.remove).
        new_filename = save_avatar(
            file,
            current_app.config["AVATAR_FOLDER"],
            current_app.config["AVATAR_SIZE_PX"],
            old_filename=None if old_is_remote else user.profile_picture,
        )
    except InvalidImageError as e:
        return jsonify({"error": str(e)}), 400

    # If a cloud storage backend is configured, this uploads the
    # just-processed local file there and removes the local copy; for the
    # default "local" backend it's a no-op that just returns the filename.
    local_path = os.path.join(current_app.config["AVATAR_FOLDER"], new_filename)
    stored = media_service.save_avatar_file(local_path)

    user.profile_picture = stored.reference
    db.session.commit()
    return jsonify({"message": "Profile photo updated.", "user": user.to_dict()}), 200


@profile_bp.delete("/avatar")
@login_required
def remove_avatar():
    user = g.current_user
    if not media_service.is_remote_url(user.profile_picture):
        delete_avatar(current_app.config["AVATAR_FOLDER"], user.profile_picture)
    user.profile_picture = None
    db.session.commit()
    return jsonify({"message": "Profile photo removed.", "user": user.to_dict()}), 200


@profile_bp.put("/password")
@login_required
def change_password():
    data = request.get_json(silent=True) or {}
    current_password = data.get("current_password") or ""
    new_password = data.get("new_password") or ""
    user = g.current_user

    # A stolen session must not be able to guess the current password offline-style:
    # at most 5 wrong guesses per user per 15 minutes (shared across workers when
    # the limiter uses Redis).
    from limits import parse
    guess_limit, guess_key = parse("5 per 15 minutes"), ("pwchange", str(user.id))
    if not limiter.limiter.test(guess_limit, *guess_key):
        return jsonify({"error": "Too many incorrect attempts. Please wait 15 minutes and try again."}), 429
    if not verify_password(current_password, user.password_hash):
        limiter.limiter.hit(guess_limit, *guess_key)
        return jsonify({"error": "Current password is incorrect."}), 400

    ok, msg = is_valid_password(new_password)
    if not ok:
        return jsonify({"error": msg}), 400

    user.password_hash = hash_password(new_password)
    user.token_version += 1
    db.session.commit()
    send_account_event(user, "password_changed", "Password changed", "Your StudyPulse password was changed successfully. If you did not make this change, contact support immediately.", critical=True, event_key=f"password-changed-{user.id}-{int(utcnow().timestamp())}")
    from app.models import UserSession
    UserSession.query.filter(UserSession.user_id == user.id, UserSession.revoked_at.is_(None)).update({"revoked_at": utcnow()})
    # All other sessions are now invalid (token_version changed); keep this one signed in.
    from app.utils.auth_utils import issue_token
    from app.services.security import set_auth_cookies
    response = jsonify({"message": "Password changed successfully."})
    set_auth_cookies(response, issue_token(user))
    return response, 200


@profile_bp.post("/deactivate")
@login_required
def deactivate_self():
    user = g.current_user
    if user.is_protected:
        return jsonify({"error": "The Super Administrator account cannot be deactivated."}), 403
    user.is_active = False
    user.deactivation_requested_at = utcnow()
    user.token_version += 1
    db.session.commit()
    send_account_event(user, "account_deactivated", "Account deactivated", "Your StudyPulse account has been deactivated as requested.", critical=True, event_key=f"account-deactivated-{user.id}-{int(utcnow().timestamp())}")
    return jsonify({"message": "Your account has been deactivated."}), 200



@profile_bp.get("/sessions")
@login_required
def list_sessions():
    from app.models import UserSession
    now = utcnow()
    rows = (UserSession.query.filter(UserSession.user_id == g.current_user.id, UserSession.revoked_at.is_(None),
                                     UserSession.expires_at > now).order_by(UserSession.last_seen.desc()).all())
    return jsonify({"sessions": [{
        "id": r.id, "current": r.id == getattr(g, "current_jti", None), "device": r.user_agent or "Unknown device",
        "ip": r.ip, "signed_in_at": r.created_at.isoformat(), "last_seen": r.last_seen.isoformat()} for r in rows]})


@profile_bp.delete("/sessions/<session_id>")
@login_required
def revoke_session(session_id):
    from app.models import UserSession
    row = UserSession.query.filter_by(id=session_id, user_id=g.current_user.id).first()
    if not row or row.revoked_at is not None:
        return jsonify({"error": "Session not found."}), 404
    row.revoked_at = utcnow()
    db.session.commit()
    return jsonify({"message": "Device signed out."})

"""
System-wide announcements (FR-NOTIFY extension): lets an Administrator or
the Super Administrator broadcast a banner-style message to every logged-in
user - e.g. "Scheduled maintenance tonight 11pm-1am" or "We're experiencing
intermittent downtime and are investigating." This is distinct from the
personal, per-topic notifications in notifications_routes.py: announcements
are operational/system messages that bypass a student's personal
notification-preference toggle, since "the system is down" is not the kind
of reminder a student should be able to silence.
"""
from datetime import datetime
from app.utils.time_utils import utcnow
from flask import Blueprint, request, jsonify, g
from app.extensions import db
from app.models import Announcement, User
from app.utils.auth_utils import login_required, admin_required
from app.services.audit import log_action
from app.services.notifications import notify

from app.utils.validators import text_field

announcements_bp = Blueprint("announcements", __name__, url_prefix="/api")

VALID_SEVERITIES = {"info", "warning", "critical"}

# Fan-out an individual "system" notification (visible in the bell icon /
# Notification Centre) to every currently active user, in addition to the
# banner. Capped so a very large user base doesn't turn "post an
# announcement" into a slow, multi-thousand-row insert on the request
# thread; past this size the banner alone (fetched by every client anyway)
# is relied on. A production deployment handling more users than this
# should move this fan-out into a background task queue (see the scaling
# report, Section 3.1) rather than raising the cap indefinitely.
MAX_FANOUT_USERS = 5000


@announcements_bp.get("/announcements/active")
@login_required
def active_announcements():
    now = utcnow()
    items = (
        Announcement.query.filter(Announcement.is_active.is_(True))
        .filter(Announcement.starts_at <= now)
        .filter((Announcement.ends_at.is_(None)) | (Announcement.ends_at >= now))
        .order_by(Announcement.created_at.desc())
        .all()
    )
    return jsonify({"announcements": [a.as_dict() for a in items]}), 200


@announcements_bp.get("/admin/announcements")
@admin_required
def list_announcements():
    items = Announcement.query.order_by(Announcement.created_at.desc()).limit(100).all()
    return jsonify({"announcements": [a.as_dict() for a in items]}), 200


@announcements_bp.post("/admin/announcements")
@admin_required
def create_announcement():
    data = request.get_json(silent=True) or {}
    title, title_err = text_field(data.get("title"), 150)
    message, message_err = text_field(data.get("message"), 2000)
    if title_err or message_err:
        return jsonify({"error": f"Title {title_err or 'ok'}; message {message_err or 'ok'}."}), 400
    severity = data.get("severity", "info")
    ends_at = data.get("ends_at")  # optional ISO datetime string

    if not title:
        return jsonify({"error": "A title is required."}), 400
    if not message:
        return jsonify({"error": "A message is required."}), 400
    if severity not in VALID_SEVERITIES:
        return jsonify({"error": "Severity must be info, warning, or critical."}), 400

    parsed_ends_at = None
    if ends_at:
        try:
            parsed_ends_at = datetime.fromisoformat(ends_at).replace(tzinfo=None)
        except (TypeError, ValueError):
            return jsonify({"error": "ends_at must be a valid ISO datetime, e.g. 2026-07-10T22:00:00."}), 400

    announcement = Announcement(
        title=title, message=message, severity=severity,
        created_by=g.current_user.id, ends_at=parsed_ends_at,
    )
    db.session.add(announcement)
    db.session.commit()
    log_action(g.current_user, "create_announcement", "announcement", announcement.id, f"[{severity}] {title}")

    # Fan out a personal "system" notification too, for visibility in each
    # user's Notification Centre, capped as described above.
    # One bulk insert, in-app only: calling notify() per user did several commits
    # and queued an email each, which timed out the request on large user bases.
    from app.models import Notification
    text = f"{title}: {message}"[:480]
    active_user_ids = [uid for (uid,) in db.session.query(User.id).filter_by(is_active=True).limit(MAX_FANOUT_USERS).all()]
    db.session.bulk_save_objects([Notification(user_id=uid, message=text, type="system") for uid in active_user_ids])
    db.session.commit()

    return jsonify({"message": "Announcement published.", "announcement": announcement.as_dict()}), 201


@announcements_bp.patch("/admin/announcements/<int:announcement_id>")
@admin_required
def update_announcement(announcement_id):
    announcement = db.session.get(Announcement, announcement_id)
    if not announcement:
        return jsonify({"error": "Announcement not found."}), 404

    data = request.get_json(silent=True) or {}
    if "is_active" in data:
        announcement.is_active = bool(data["is_active"])
    if "title" in data:
        new_title, err = text_field(data["title"], 150)
        if err:
            return jsonify({"error": f"Title {err}."}), 400
        if new_title:
            announcement.title = new_title
    if "message" in data:
        new_message, err = text_field(data["message"], 2000)
        if err:
            return jsonify({"error": f"Message {err}."}), 400
        if new_message:
            announcement.message = new_message
    if "severity" in data and data["severity"] in VALID_SEVERITIES:
        announcement.severity = data["severity"]

    db.session.commit()
    log_action(g.current_user, "update_announcement", "announcement", announcement.id, f"is_active={announcement.is_active}")
    return jsonify({"message": "Announcement updated.", "announcement": announcement.as_dict()}), 200


@announcements_bp.delete("/admin/announcements/<int:announcement_id>")
@admin_required
def delete_announcement(announcement_id):
    announcement = db.session.get(Announcement, announcement_id)
    if not announcement:
        return jsonify({"error": "Announcement not found."}), 404
    db.session.delete(announcement)
    db.session.commit()
    log_action(g.current_user, "delete_announcement", "announcement", announcement_id)
    return jsonify({"message": "Announcement deleted."}), 200

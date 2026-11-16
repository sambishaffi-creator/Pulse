from datetime import datetime, timedelta
from app.utils.time_utils import local_now
from flask import Blueprint, jsonify, g
from app.extensions import db
from app.models import Notification, ScheduleEntry
from app.utils.auth_utils import login_required
from app.services.notifications import notify

notifications_bp = Blueprint("notifications", __name__, url_prefix="/api/notifications")


def _refresh_schedule_notifications(user):
    """Lazy reminder engine; NotificationContext polls this endpoint regularly.
    The same logic also runs on a schedule (see app/tasks.py)."""
    from app.services.session_reminders import process_entries, replan_schedules
    pending = ScheduleEntry.query.filter_by(user_id=user.id, status="Pending").all()
    replan = set()
    missed, reminded = process_entries(pending, replan_users=replan)
    if missed or reminded or replan:
        db.session.commit()
    if replan:
        replan_schedules(replan)


@notifications_bp.get("")
@login_required
def list_notifications():
    _refresh_schedule_notifications(g.current_user)
    items = Notification.query.filter_by(user_id=g.current_user.id).order_by(Notification.created_at.desc()).all()
    return jsonify({"notifications": [n.as_dict() for n in items]}), 200


@notifications_bp.patch("/<int:notification_id>/read")
@login_required
def mark_read(notification_id):
    n = Notification.query.filter_by(id=notification_id, user_id=g.current_user.id).first()
    if not n:
        return jsonify({"error": "Notification not found."}), 404
    n.is_read = True
    db.session.commit()
    return jsonify({"message": "Marked as read."}), 200


@notifications_bp.patch("/read-all")
@login_required
def mark_all_read():
    Notification.query.filter_by(user_id=g.current_user.id, is_read=False).update({"is_read": True})
    db.session.commit()
    return jsonify({"message": "All notifications marked as read."}), 200


@notifications_bp.delete("/<int:notification_id>")
@login_required
def dismiss_notification(notification_id):
    n = Notification.query.filter_by(id=notification_id, user_id=g.current_user.id).first()
    if not n:
        return jsonify({"error": "Notification not found."}), 404
    db.session.delete(n)
    db.session.commit()
    return jsonify({"message": "Notification dismissed."}), 200


@notifications_bp.delete("/clear-all")
@login_required
def clear_all():
    Notification.query.filter_by(user_id=g.current_user.id).delete()
    db.session.commit()
    return jsonify({"message": "All notifications cleared."}), 200

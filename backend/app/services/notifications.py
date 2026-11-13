from app.extensions import db
from app.models import Notification, User

EMAIL_NOTIFICATION_MAP = {
    "account": ("Account update", "transactional", True),
    "upload_complete": ("Study material update", "transactional", False),
    "quiz_unlock": ("Your StudyPulse quiz is ready", "quiz_reminder", False),
    "session_reminder": ("Study session reminder", "study_reminder", False),
    "session_missed": ("Missed study session", "study_reminder", False),
    "mastery_drop": ("Study progress update", "progress", False),
    "subscription": ("Subscription update", "transactional", True),
    "system": ("StudyPulse system notice", "product", False),
}


def notify(user_id: int, message: str, ntype: str, email_event_key: str = None):
    """Create an in-app notification and, for important event types, mirror it
    to the verified email channel. Email failures never break the primary
    application transaction."""
    user = db.session.get(User, user_id)
    if not user:
        return None
    if ntype != "system" and not user.notifications_enabled:
        # Email remains independent of the in-app preference toggle.
        n = None
    else:
        n = Notification(user_id=user_id, message=message, type=ntype)
        db.session.add(n)
        db.session.commit()

    email_meta = EMAIL_NOTIFICATION_MAP.get(ntype)
    if email_meta and getattr(user, "email_verified", False):
        try:
            from app.services.email_service import send_event_email
            title, category, critical = email_meta
            send_event_email(
                user, ntype, title, message, category=category, critical=critical,
                event_key=email_event_key or f"notification-{ntype}-{n.id if n else 'email'}-{hash(message) & 0xfffffff}",
            )
        except Exception as exc:  # noqa: BLE001
            from flask import current_app
            current_app.logger.warning("[notifications] Email mirror failed: %s", exc)
    return n

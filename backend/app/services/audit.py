from app.extensions import db
from app.models import AuditLog


def log_action(actor, action: str, target_type: str = None, target_id: int = None, details: str = None):
    entry = AuditLog(
        actor_id=actor.id if actor else None,
        actor_email=actor.email if actor else "system",
        action=action,
        target_type=target_type,
        target_id=target_id,
        details=details,
    )
    db.session.add(entry)
    db.session.commit()
    return entry

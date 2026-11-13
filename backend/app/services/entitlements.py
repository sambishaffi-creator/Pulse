from datetime import datetime
from app.utils.time_utils import utcnow
from app.models import Subscription, UserDiscount, Role


def has_active_access(user) -> bool:
    """Return whether a user currently has premium access."""
    if user.role in (Role.ADMIN, Role.SUPERADMIN):
        return True
    now = utcnow()
    subscription = (Subscription.query.filter_by(user_id=user.id, status="active")
                    .filter((Subscription.expires_at.is_(None)) | (Subscription.expires_at > now))
                    .first())
    if subscription:
        return True
    grant = (UserDiscount.query.filter_by(user_id=user.id)
             .join(UserDiscount.discount)
             .filter(UserDiscount.discount.has(is_active=True))
             .filter((UserDiscount.expires_at.is_(None)) | (UserDiscount.expires_at > now))
             .first())
    return grant is not None

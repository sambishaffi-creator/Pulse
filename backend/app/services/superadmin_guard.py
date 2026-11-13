"""
Super Administrator protection.

The single, designated Super Administrator account (created only by the
`init_db.py` bootstrap script, never via the API) is marked `is_protected =
True` in the database. This module is the ONE place that decides whether a
given mutation is allowed to touch a user record, so every route that can
deactivate, delete, or change the role of an account must call
`ensure_mutable(target_user)` first.

This guarantees system-wide, in one auditable place, that:
    - The Super Administrator can never be deleted.
    - The Super Administrator can never be deactivated.
    - The Super Administrator's role can never be changed (demoted).
    - No other user can ever be granted `is_protected = True` through the API
      (there is deliberately no route that sets this flag at all).
"""


class ProtectedAccountError(Exception):
    pass


def ensure_mutable(target_user):
    """Raise ProtectedAccountError if target_user must never be modified."""
    if target_user is not None and target_user.is_protected:
        raise ProtectedAccountError(
            "This account is the protected Super Administrator and cannot be modified, "
            "deactivated, deleted, or demoted."
        )


def is_protected(user) -> bool:
    return bool(user and user.is_protected)

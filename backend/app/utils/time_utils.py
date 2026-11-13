"""Shared time helper.

datetime.utcnow() is deprecated as of Python 3.12 (the version this project's
Dockerfile pins) and will eventually be removed. Its replacement,
datetime.now(timezone.utc), returns a timezone-*aware* datetime, but every
DateTime column in app/models.py is declared without timezone=True, so the
database stores and returns naive datetimes, and the rest of the codebase
compares/subtracts naive datetimes throughout (e.g. `locked_until >
datetime.utcnow()`). Mixing naive and aware datetimes raises
`TypeError: can't compare offset-naive and offset-aware datetimes`.

utcnow() below gives the same *value* as datetime.utcnow() (naive, UTC) via
the non-deprecated API, so it's a drop-in replacement that doesn't require
a database migration to timezone-aware columns or an audit of every
comparison site. If the schema is ever migrated to timezone-aware columns,
this is the one place to change.
"""
from datetime import datetime, timezone


def utcnow() -> datetime:
    """Naive UTC "now", via the non-deprecated timezone-aware API."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _app_tz():
    import os
    from zoneinfo import ZoneInfo
    try:
        return ZoneInfo(os.environ.get("APP_TIMEZONE", "Africa/Nairobi"))
    except Exception:  # unknown zone name or tzdata missing: fall back to UTC
        return timezone.utc


def local_now() -> datetime:
    """Naive wall-clock "now" in the app's timezone (default Africa/Nairobi).

    User-entered times (availability windows, blackouts, session start times) are
    naive local times, so comparisons against them must use this, not utcnow().
    """
    return datetime.now(_app_tz()).replace(tzinfo=None)


def local_today():
    return local_now().date()

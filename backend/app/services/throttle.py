"""Small helpers over the Flask-Limiter storage for per-key throttles that are
not tied to one route (per account, per target email, ...)."""
from limits import parse

from app.extensions import limiter


def _item(rule):
    return parse(rule)


def is_blocked(kind, key, rule):
    """True if `key` has already used up `rule` (does not consume a hit)."""
    return not limiter.limiter.test(_item(rule), kind, str(key)[:300])


def record(kind, key, rule):
    """Consume one hit. Returns False once the limit has been exceeded."""
    return limiter.limiter.hit(_item(rule), kind, str(key)[:300])


def clear(kind, key, rule):
    limiter.limiter.clear(_item(rule), kind, str(key)[:300])

"""Regression tests for the security/correctness fixes from the V12 audit."""
import pytest

from app.models import EmailOutbox, Role
from tests.conftest import auth_headers, make_user


# ---- geo_restriction: X-Forwarded-For must not be trusted blindly ---------

@pytest.fixture()
def geo_app(app):
    app.config.update(GEO_RESTRICTION_MODE="cloudflare", GEO_ALLOWED_COUNTRY="KE",
                      GEO_BYPASS_IPS=["127.0.0.1"], GEO_FAIL_MODE="closed")
    # create_app() only registers the hook when the mode is non-"off" at
    # startup, so register it explicitly for this per-test app instance.
    from app.services.geo_restriction import enforce_geo_restriction
    app.before_request(enforce_geo_restriction)
    return app


def _get(client, **headers):
    return client.get("/api/auth/me", headers=headers, environ_base={"REMOTE_ADDR": "203.0.113.9"})


def test_spoofed_xff_cannot_reach_the_bypass_list_without_a_trusted_proxy(geo_app, client):
    geo_app.config["TRUST_PROXY_HOPS"] = 0
    resp = _get(client, **{"X-Forwarded-For": "127.0.0.1", "CF-IPCountry": "US"})
    assert resp.status_code == 403  # geo check still enforced; header ignored


def test_bypass_list_still_works_for_the_real_peer_address(geo_app, client):
    resp = client.get("/api/auth/me", headers={"CF-IPCountry": "US"}, environ_base={"REMOTE_ADDR": "127.0.0.1"})
    assert resp.status_code != 403


def test_geo_ip_uses_trusted_hop_not_leftmost_entry(geo_app):
    from app.services.geo_restriction import _client_ip
    geo_app.config["TRUST_PROXY_HOPS"] = 1
    with geo_app.test_request_context("/", headers={"X-Forwarded-For": "127.0.0.1, 198.51.100.7"},
                                      environ_base={"REMOTE_ADDR": "10.0.0.1"}):
        assert _client_ip() == "198.51.100.7"  # appended by our proxy; leftmost is attacker-controlled
    geo_app.config["TRUST_PROXY_HOPS"] = 0
    with geo_app.test_request_context("/", headers={"X-Forwarded-For": "127.0.0.1"},
                                      environ_base={"REMOTE_ADDR": "10.0.0.1"}):
        assert _client_ip() == "10.0.0.1"


# ---- issue-report admin email: user text must be HTML-escaped -------------

def test_issue_alert_email_escapes_user_supplied_html(client, db, admin_user):
    evil = make_user(db, email="evil@example.com", role=Role.STUDENT)
    evil.name = '<img src=x onerror=alert(1)>Eve'
    db.session.commit()
    resp = client.post("/api/issues", headers=auth_headers(evil),
                       data={"description": "broken", "affected_feature": '<a href="http://evil">click</a>'})
    assert resp.status_code == 201
    alerts = EmailOutbox.query.filter_by(event_type="issue_admin_alert").all()
    assert alerts
    for row in alerts:
        assert "<img" not in row.html_body and "<a href" not in row.html_body
        assert "&lt;img" in row.html_body and "&lt;a href" in row.html_body


# ---- JWT: `sub` must be a string (PyJWT >= 2.10 enforces RFC 7519) --------

def test_token_subject_is_a_string_and_roundtrips(app, student_user):
    from app.utils.auth_utils import decode_token, issue_token
    with app.app_context():
        payload = decode_token(issue_token(student_user))
    assert payload["sub"] == str(student_user.id)


# ---- ReviewItem defaults must exist before the row is flushed -------------

def test_new_review_item_has_usable_defaults_before_flush():
    from app.feature_models import ReviewItem
    item = ReviewItem(user_id=1, topic_id=1)
    assert (item.interval_days, item.repetitions, item.ease) == (1, 0, 2.5)
    assert item.due_at is not None


# ---- utcnow helper ---------------------------------------------------------

def test_utcnow_is_naive_utc_and_not_deprecated():
    import warnings
    from datetime import datetime, timezone
    from app.utils.time_utils import utcnow
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        now = utcnow()
    assert now.tzinfo is None
    assert abs((now - datetime.now(timezone.utc).replace(tzinfo=None)).total_seconds()) < 5


def test_no_deprecated_utcnow_or_query_get_left_in_app_code():
    import pathlib, re
    offenders = []
    for path in pathlib.Path("app").rglob("*.py"):
        if path.name == "time_utils.py":
            continue
        text = path.read_text()
        if re.search(r"datetime\.utcnow\b", text) or re.search(r"\.query\.get\(", text):
            offenders.append(str(path))
    assert offenders == []

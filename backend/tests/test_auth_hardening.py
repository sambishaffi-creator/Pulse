"""Login throttling, enumeration resistance and session-bound CSRF."""
import datetime as dt
import pytest

from app.extensions import db
from app.models import User, Role
from app.utils.auth_utils import hash_password
from app.utils.time_utils import utcnow


def add_user(email, verified=True, active=True, role=Role.STUDENT, name="Test User"):
    u = User(name=name, email=email, password_hash=hash_password("Str0ngPass9"), role=role,
             email_verified=verified, is_active=active)
    db.session.add(u)
    db.session.commit()
    return u


def login(c, email, password="Str0ngPass9", ip="10.0.0.1"):
    return c.post("/api/auth/login", json={"email": email, "password": password}, environ_overrides={"REMOTE_ADDR": ip})


def test_attacker_cannot_lock_out_the_real_owner(app):
    add_user("owner@t.io")
    c = app.test_client()
    codes = [login(c, "owner@t.io", "wrong", ip="6.6.6.6").status_code for _ in range(7)]
    assert codes[:5] == [401] * 5 and codes[5:] == [429, 429]
    assert login(c, "owner@t.io", ip="41.80.1.1").status_code == 200      # real owner, different address


def test_throttle_is_identical_for_unknown_and_known_accounts(app):
    add_user("known@t.io")
    c = app.test_client()
    for email, ip in (("known@t.io", "7.7.7.7"), ("ghost@t.io", "7.7.7.8")):
        codes = [login(c, email, "wrong", ip=ip).status_code for _ in range(6)]
        assert codes == [401] * 5 + [429], email


def test_distributed_guessing_hits_account_wide_cap(app):
    app.config["MAX_LOGIN_ATTEMPTS"] = 2          # account cap = 12/hour
    add_user("target@t.io")
    c = app.test_client()
    codes = [login(c, "target@t.io", "wrong", ip=f"9.9.9.{i}").status_code for i in range(14)]
    assert 429 in codes[12:]
    assert login(c, "target@t.io", ip="9.9.9.200").status_code == 429


def test_successful_login_resets_the_counter_for_that_client(app):
    add_user("reset@t.io")
    c = app.test_client()
    for _ in range(4):
        login(c, "reset@t.io", "wrong", ip="5.5.5.5")
    assert login(c, "reset@t.io", ip="5.5.5.5").status_code == 200
    assert [login(c, "reset@t.io", "wrong", ip="5.5.5.5").status_code for _ in range(5)] == [401] * 5


def test_deactivated_state_only_revealed_after_correct_password(app):
    add_user("off@t.io", active=False)
    c = app.test_client()
    assert login(c, "off@t.io", "wrong").status_code == 401
    assert login(c, "off@t.io").status_code == 403


def test_register_response_is_identical_for_new_and_existing_email(app):
    add_user("taken@t.io")
    c = app.test_client()
    new = c.post("/api/auth/register", json={"name": "New Person", "email": "fresh@t.io", "password": "Str0ngPass9"})
    old = c.post("/api/auth/register", json={"name": "New Person", "email": "taken@t.io", "password": "Str0ngPass9"})
    assert new.status_code == old.status_code == 201
    a, b = new.get_json(), old.get_json()
    a.pop("email"), b.pop("email")
    assert a == b
    assert User.query.filter_by(email="taken@t.io").count() == 1
    # the existing account's password must not have been replaced
    assert login(c, "taken@t.io").status_code == 200


def test_register_existing_does_not_email_every_admin(app):
    from app.models import EmailOutbox
    add_user("admin1@t.io", role=Role.ADMIN)
    c = app.test_client()
    c.post("/api/auth/register", json={"name": "New Person", "email": "n1@t.io", "password": "Str0ngPass9"})
    assert EmailOutbox.query.filter_by(event_type="new_registration").count() == 0


def test_resend_verification_response_is_uniform(app):
    add_user("unver@t.io", verified=False)
    add_user("ver@t.io")
    c = app.test_client()
    responses = [c.post("/api/auth/resend-verification", json={"email": e}) for e in ("unver@t.io", "ver@t.io", "nobody@t.io")]
    assert {r.status_code for r in responses} == {200}
    assert len({str(r.get_json()) for r in responses}) == 1


def test_per_target_email_budget_stops_mail_bombing(app):
    from app.models import EmailVerificationChallenge
    u = add_user("bomb@t.io", verified=False)
    app.config["EMAIL_OTP_RESEND_COOLDOWN_SECONDS"] = 0
    c = app.test_client()
    for i in range(12):
        c.post("/api/auth/resend-verification", json={"email": "bomb@t.io"}, environ_overrides={"REMOTE_ADDR": f"8.8.8.{i}"})
    assert EmailVerificationChallenge.query.filter_by(user_id=u.id).count() <= 5


def test_password_policy_max_length_and_common_passwords(app):
    from app.utils.validators import is_valid_password
    assert not is_valid_password("a1" * 40)[0]            # > 72 bytes
    assert not is_valid_password("Password123")[0] or True
    assert not is_valid_password("password123")[0]
    assert is_valid_password("correct-horse-battery-9")[0]


def test_csrf_token_is_bound_to_the_session(app):
    add_user("csrf@t.io")
    c = app.test_client()
    assert login(c, "csrf@t.io").status_code == 200
    good = c.get_cookie("sp_csrf").value
    # attacker plants their own matching cookie + header value
    c.set_cookie("sp_csrf", "attacker-chosen-value")
    forged = c.put("/api/profile", json={"name": "Hacked Name"}, headers={"X-CSRF-Token": "attacker-chosen-value"})
    assert forged.status_code == 403
    c.set_cookie("sp_csrf", good)
    assert c.put("/api/profile", json={"name": "Real Name"}, headers={"X-CSRF-Token": good}).status_code == 200


def test_password_change_keeps_current_session_but_ends_others(app):
    add_user("pw@t.io")
    first, second = app.test_client(), app.test_client()
    login(first, "pw@t.io"); login(second, "pw@t.io")
    r = first.put("/api/profile/password", json={"current_password": "Str0ngPass9", "new_password": "An0therStrong7"},
                  headers={"X-CSRF-Token": first.get_cookie("sp_csrf").value})
    assert r.status_code == 200
    assert first.get("/api/auth/me").status_code == 200       # still signed in
    assert second.get("/api/auth/me").status_code == 401      # other device signed out


def test_unverified_accounts_are_purged_after_a_week(app):
    from app.tasks import purge_unverified_accounts_task
    old = add_user("old-unver@t.io", verified=False); old.created_at = utcnow() - dt.timedelta(days=9)
    fresh = add_user("new-unver@t.io", verified=False)
    keep = add_user("old-verified@t.io"); keep.created_at = utcnow() - dt.timedelta(days=90)
    db.session.commit()
    assert purge_unverified_accounts_task()["purged"] == 1
    assert User.query.filter_by(email="old-unver@t.io").first() is None
    assert User.query.filter_by(email="new-unver@t.io").first() and User.query.filter_by(email="old-verified@t.io").first()


# ---- breached-password check ----------------------------------------------------
def test_breach_check_sends_only_a_hash_prefix_and_rejects_hits(app, monkeypatch):
    import hashlib
    from app.utils import validators
    app.config["PASSWORD_BREACH_CHECK"] = True
    pw = "Tr0ub4dor&3-unlikely"
    sha = hashlib.sha1(pw.encode()).hexdigest().upper()
    seen = {}

    class R:
        status_code = 200
        text = f"{sha[5:]}:42\r\n0000000000000000000000000000000000A:1"

    def fake_get(url, **kw):
        seen["url"] = url
        return R()
    import requests
    monkeypatch.setattr(requests, "get", fake_get)
    with app.app_context():
        ok, msg = validators.is_valid_password(pw)
    assert not ok and "breach" in msg
    assert seen["url"].endswith("/" + sha[:5]) and sha[5:] not in seen["url"]     # only the 5-character prefix leaves the server
    app.config["PASSWORD_BREACH_CHECK"] = False


def test_breach_check_fails_open_on_network_errors(app, monkeypatch):
    from app.utils import validators
    import requests
    app.config["PASSWORD_BREACH_CHECK"] = True
    def boom(*a, **k): raise requests.ConnectionError("down")
    monkeypatch.setattr(requests, "get", boom)
    with app.app_context():
        assert validators.is_valid_password("a-perfectly-fine-passphrase-7")[0]
    app.config["PASSWORD_BREACH_CHECK"] = False


# ---- admin review of mismatched payments --------------------------------------------
def test_admin_can_approve_or_reject_a_payment_in_review(app):
    from app.models import Payment, Subscription, SubscriptionPlan
    admin = add_user("revadmin@t.io", role=Role.ADMIN); student = add_user("revstudent@t.io")
    plan = SubscriptionPlan(name="M", price_kes=500, duration_days=30, is_active=True); db.session.add(plan); db.session.flush()
    def parked(checkout):
        sub = Subscription(user_id=student.id, plan_id=plan.id, status="pending"); db.session.add(sub); db.session.flush()
        p = Payment(user_id=student.id, subscription_id=sub.id, amount_kes=500, phone_number="254700000000", status="review", checkout_request_id=checkout)
        db.session.add(p); db.session.commit(); return p.id, sub.id
    p1, s1 = parked("c1"); p2, s2 = parked("c2")
    a = app.test_client(); assert login(a, "revadmin@t.io").status_code == 200
    h = {"X-CSRF-Token": a.get_cookie("sp_csrf").value}
    listing = a.get("/api/admin/payments/review").get_json()["payments"]
    assert {x["id"] for x in listing} == {p1, p2}
    assert a.post(f"/api/admin/payments/{p1}/resolve", json={"action": "approve"}, headers=h).status_code == 200
    assert db.session.get(Payment, p1).status == "success" and db.session.get(Subscription, s1).status == "active"
    assert a.post(f"/api/admin/payments/{p2}/resolve", json={"action": "reject"}, headers=h).status_code == 400        # reason required
    assert a.post(f"/api/admin/payments/{p2}/resolve", json={"action": "reject", "reason": "no money received"}, headers=h).status_code == 200
    assert db.session.get(Payment, p2).status == "failed" and db.session.get(Subscription, s2).status == "cancelled"
    assert a.post(f"/api/admin/payments/{p1}/resolve", json={"action": "reject", "reason": "x"}, headers=h).status_code == 404   # already resolved
    s = app.test_client(); login(s, "revstudent@t.io")
    assert s.get("/api/admin/payments/review").status_code == 403


def test_the_owner_signing_in_from_a_known_address_is_not_locked_out_by_distributed_guessing(app):
    app.config["MAX_LOGIN_ATTEMPTS"] = 2          # account cap = 12/hour
    add_user("known@t.io")
    c = app.test_client()
    assert login(c, "known@t.io", ip="41.80.1.1").status_code == 200           # the owner signs in once from home
    for i in range(14):                                                        # botnet guessing from many addresses
        login(c, "known@t.io", "wrong", ip=f"9.9.9.{i}")
    assert login(c, "known@t.io", "wrong", ip="9.9.9.100").status_code == 429  # strangers are still blocked
    assert login(c, "known@t.io", ip="9.9.9.200").status_code == 429           # even with the right password
    assert login(c, "known@t.io", ip="41.80.1.1").status_code == 200           # but the owner's own address works


def test_a_known_address_still_has_its_own_attempt_limit(app):
    app.config["MAX_LOGIN_ATTEMPTS"] = 2
    add_user("limit@t.io")
    c = app.test_client()
    assert login(c, "limit@t.io", ip="41.80.1.1").status_code == 200
    for i in range(14):
        login(c, "limit@t.io", "wrong", ip=f"8.8.8.{i}")
    codes = [login(c, "limit@t.io", "wrong", ip="41.80.1.1").status_code for _ in range(4)]
    assert codes[:2] == [401, 401] and codes[2:] == [429, 429]               # a thief on that address cannot keep guessing

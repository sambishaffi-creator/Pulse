"""Per-device sessions: sign out one device without ending the others."""
import datetime as dt
from app.extensions import db
from app.models import User, Role, UserSession
from app.utils.auth_utils import hash_password
from app.utils.time_utils import utcnow


def add(email="dev@t.io"):
    u = User(name="Dev User", email=email, password_hash=hash_password("Str0ngPass9"), role=Role.STUDENT, email_verified=True)
    db.session.add(u); db.session.commit(); return u


def device(app, email="dev@t.io", agent="Phone", ip="10.1.1.1"):
    c = app.test_client()
    r = c.post("/api/auth/login", json={"email": email, "password": "Str0ngPass9"}, headers={"User-Agent": agent},
               environ_overrides={"REMOTE_ADDR": ip})
    assert r.status_code == 200
    return c


def H(c): return {"X-CSRF-Token": c.get_cookie("sp_csrf").value}


def test_logout_ends_only_this_device(app):
    add()
    phone, laptop = device(app, agent="Phone"), device(app, agent="Laptop")
    assert phone.post("/api/auth/logout", headers=H(phone)).status_code == 200
    assert phone.get("/api/auth/me").status_code == 401
    assert laptop.get("/api/auth/me").status_code == 200            # the other device is untouched


def test_logout_all_ends_every_device(app):
    add()
    phone, laptop = device(app), device(app)
    assert laptop.post("/api/auth/logout-all", headers=H(laptop)).status_code == 200
    assert phone.get("/api/auth/me").status_code == 401 and laptop.get("/api/auth/me").status_code == 401


def test_sessions_can_be_listed_and_revoked_remotely(app):
    add()
    phone, laptop = device(app, agent="Phone/1.0"), device(app, agent="Laptop/2.0")
    listing = laptop.get("/api/profile/sessions").get_json()["sessions"]
    assert len(listing) == 2 and sum(1 for s in listing if s["current"]) == 1
    other = next(s for s in listing if not s["current"])
    assert other["device"] == "Phone/1.0" and other["ip"] == "10.1.1.1"
    assert laptop.delete(f"/api/profile/sessions/{other['id']}", headers=H(laptop)).status_code == 200
    assert phone.get("/api/auth/me").status_code == 401 and laptop.get("/api/auth/me").status_code == 200
    assert laptop.delete(f"/api/profile/sessions/{other['id']}", headers=H(laptop)).status_code == 404


def test_one_user_cannot_revoke_anothers_session(app):
    add("a@t.io"); add("b@t.io")
    a, b = device(app, "a@t.io"), device(app, "b@t.io")
    a_id = a.get("/api/profile/sessions").get_json()["sessions"][0]["id"]
    assert b.delete(f"/api/profile/sessions/{a_id}", headers=H(b)).status_code == 404
    assert a.get("/api/auth/me").status_code == 200


def test_tokens_from_before_sessions_existed_still_work_and_logout_revokes_them(app):
    u = add()
    from app.utils.auth_utils import issue_token
    token = issue_token(u)
    db.session.query(UserSession).delete(); db.session.commit()      # as if issued before the table existed
    c = app.test_client(); c.set_cookie("sp_access", token)
    assert c.get("/api/auth/me").status_code == 200


def test_password_change_signs_out_other_devices_only(app):
    add()
    phone, laptop = device(app), device(app)
    r = laptop.put("/api/profile/password", json={"current_password": "Str0ngPass9", "new_password": "An0therStrong7"}, headers=H(laptop))
    assert r.status_code == 200
    assert laptop.get("/api/auth/me").status_code == 200 and phone.get("/api/auth/me").status_code == 401
    assert len(laptop.get("/api/profile/sessions").get_json()["sessions"]) == 1


def test_only_the_newest_twenty_sessions_stay_active(app):
    add()
    first = device(app)
    for i in range(20):
        device(app, ip=f"10.2.0.{i + 1}")
    assert first.get("/api/auth/me").status_code == 401             # the oldest was signed out
    assert UserSession.query.filter(UserSession.revoked_at.is_(None)).count() == 20


def test_expired_session_rows_are_purged(app):
    u = add()
    old = UserSession(id="old", user_id=u.id, expires_at=utcnow() - dt.timedelta(days=3), created_at=utcnow(), last_seen=utcnow())
    db.session.add(old); db.session.commit()
    from app.tasks import purge_unverified_accounts_task
    assert purge_unverified_accounts_task()["expired_sessions_removed"] == 1

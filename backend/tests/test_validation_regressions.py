"""Regressions found during the V13 validation audit."""
from reportlab.platypus import SimpleDocTemplate, Paragraph
from reportlab.lib.styles import getSampleStyleSheet
from xml.sax.saxutils import escape


def test_msisdn_normalisation():
    from app.routes.payments import _normalize_msisdn as n
    for raw in ("0712345678", "712345678", "+254712345678", "254 712 345 678"):
        assert n(raw) == "254712345678"


def test_report_text_is_escaped(tmp_path):
    st = getSampleStyleSheet()
    hostile = "<img src='http://127.0.0.1:9/x.png'/> & <b"
    SimpleDocTemplate(str(tmp_path / "t.pdf")).build([Paragraph(escape(hostile), st["Normal"])])


def test_trend_defaults_to_neutral_without_history(app):
    from app.services.decision_engine import _recent_quiz_data
    with app.app_context():
        recent, avg, trend = _recent_quiz_data(999999, 999999)
        assert recent is None and avg is None and trend == 50.0


# ---- second-pass regressions -------------------------------------------------
def _login(app, email, role=None):
    from app.extensions import db
    from app.models import User, Role
    from app.utils.auth_utils import hash_password
    with app.app_context():
        if not User.query.filter_by(email=email).first():
            db.session.add(User(name="T User", email=email, password_hash=hash_password("Passw0rd1"),
                                role=role or Role.STUDENT, email_verified=True))
            db.session.commit()
    c = app.test_client()
    assert c.post("/api/auth/login", json={"email": email, "password": "Passw0rd1"}).status_code == 200
    return c


def _post(c, method, url, **kw):
    tok = c.get_cookie("sp_csrf")
    return c.open(url, method=method, headers={"X-CSRF-Token": tok.value if tok else ""}, **kw)


def test_json_array_body_is_400_not_500(app):
    c = app.test_client()
    assert c.post("/api/auth/login", json=[1, 2]).status_code == 400


def test_unmatched_urls_do_not_grow_stats(app):
    from app.services import activity_tracker as at
    c = app.test_client()
    before = len(at._api_stats)
    for i in range(50):
        c.get(f"/api/does-not-exist/{i}")
    assert len(at._api_stats) - before <= 1


def test_plan_price_must_be_finite(app):
    from app.models import Role
    c = _login(app, "root-reg@t.io", Role.SUPERADMIN)
    for bad in ("nan", "inf", 1e308, -1):
        r = _post(c, "POST", "/api/superadmin/subscriptions/plans", json={"name": "P", "price_kes": bad, "duration_days": 30})
        assert r.status_code == 400, bad


def test_profile_name_validation(app):
    c = _login(app, "prof-reg@t.io")
    assert _post(c, "PUT", "/api/profile", json={"name": 123}).status_code == 400
    assert _post(c, "PUT", "/api/profile", json={"name": "x" * 5000}).status_code == 400


def test_superadmin_can_remove_user_with_data(app):
    from app.models import Role, User
    c = _login(app, "root-reg2@t.io", Role.SUPERADMIN)
    s = _login(app, "victim-reg@t.io")
    _post(s, "POST", "/api/availability/windows", json={"day_of_week": 1, "start_time": "09:00", "end_time": "11:00"})
    with app.app_context():
        uid = User.query.filter_by(email="victim-reg@t.io").first().id
    assert _post(c, "DELETE", f"/api/superadmin/users/{uid}").status_code == 200


def test_reset_request_message_is_uniform(app):
    c = app.test_client()
    a = c.post("/api/auth/reset-password/request", json={"email": "nobody-here@t.io"})
    _login(app, "known-reg@t.io")
    b = c.post("/api/auth/reset-password/request", json={"email": "known-reg@t.io"})
    assert a.status_code == b.status_code == 200 and a.get_json() == b.get_json()


def test_payment_callback_exempt_from_maintenance_and_geo():
    from app.services import access_control, geo_restriction
    assert "/api/payments/callback" in access_control.EXEMPT_PATH_PREFIXES
    assert "/api/payments/callback" in geo_restriction.EXEMPT_PATH_PREFIXES


def test_student_cannot_create_programs(app):
    c = _login(app, "prog-reg@t.io")
    assert _post(c, "POST", "/api/v13/programs", json={"name": "X"}).status_code == 403


def test_local_now_is_nairobi_ahead_of_utc(monkeypatch):
    from app.utils.time_utils import local_now, utcnow
    monkeypatch.delenv("APP_TIMEZONE", raising=False)
    offset = (local_now() - utcnow()).total_seconds()
    assert 3 * 3600 - 5 < offset < 3 * 3600 + 5


# ---- third pass: known-gap fixes ---------------------------------------------
def test_export_covers_all_student_data_and_no_secrets(app):
    import datetime as dt, json
    c = _login(app, "export-reg@t.io")
    today = dt.date.today()
    r = _post(c, "POST", "/api/semesters", json={"semester_name": "S", "start_date": str(today),
                                                "end_date": str(today + dt.timedelta(days=60))})
    sid = r.get_json().get("semester", r.get_json())["id"]
    _post(c, "POST", "/api/availability/windows", json={"day_of_week": 1, "start_time": "09:00", "end_time": "11:00"})
    res = c.get("/api/intelligence/export")
    assert res.status_code == 200
    body = json.loads(res.data)
    for key in ("semesters", "units", "topics", "documents", "quiz_sessions", "schedule", "availability_windows",
                "notifications", "subscriptions", "payments", "evidence_events", "study_groups", "goals"):
        assert key in body, key
    assert any(s["id"] == sid for s in body["semesters"])
    assert body["availability_windows"]
    text = res.data.decode().lower()
    assert "password_hash" not in text and "reset_token" not in text and "file_path" not in text


def test_study_group_lifecycle(app):
    owner = _login(app, "grp-owner@t.io")
    member = _login(app, "grp-member@t.io")
    outsider = _login(app, "grp-out@t.io")
    created = _post(owner, "POST", "/api/intelligence/groups", json={"name": "Maths"}).get_json()
    gid, code = created["id"], created["invite_code"]
    assert _post(member, "POST", "/api/intelligence/groups/join", json={"invite_code": code}).status_code == 200
    listing = member.get("/api/intelligence/groups").get_json()["groups"][0]
    assert listing["invite_code"] is None and listing["is_owner"] is False
    assert member.get(f"/api/intelligence/groups/{gid}/members").status_code == 200
    assert outsider.get(f"/api/intelligence/groups/{gid}/members").status_code == 404
    assert _post(member, "POST", f"/api/intelligence/groups/{gid}/rotate-invite").status_code == 404
    new_code = _post(owner, "POST", f"/api/intelligence/groups/{gid}/rotate-invite").get_json()["invite_code"]
    assert new_code != code
    assert _post(outsider, "POST", "/api/intelligence/groups/join", json={"invite_code": code}).status_code == 404
    assert _post(member, "DELETE", f"/api/intelligence/groups/{gid}").status_code == 404
    assert _post(member, "POST", f"/api/intelligence/groups/{gid}/leave").status_code == 200
    assert owner.get("/api/intelligence/groups").get_json()["groups"][0]["member_count"] == 1
    assert _post(owner, "DELETE", f"/api/intelligence/groups/{gid}").status_code == 200


def test_group_owner_leaving_transfers_ownership(app):
    owner = _login(app, "grp-owner2@t.io")
    member = _login(app, "grp-member2@t.io")
    created = _post(owner, "POST", "/api/intelligence/groups", json={"name": "G"}).get_json()
    _post(member, "POST", "/api/intelligence/groups/join", json={"invite_code": created["invite_code"]})
    assert _post(owner, "POST", f"/api/intelligence/groups/{created['id']}/leave").status_code == 200
    assert member.get("/api/intelligence/groups").get_json()["groups"][0]["is_owner"] is True


def test_password_change_guess_limit(app):
    c = _login(app, "pwlimit-reg@t.io")
    codes = [_post(c, "PUT", "/api/profile/password", json={"current_password": "wrong", "new_password": "Newpass123"}).status_code
             for _ in range(7)]
    assert codes[:5] == [400] * 5 and codes[5:] == [429, 429]


def test_cloudflare_header_ignored_unless_trusted(app, monkeypatch):
    from app.services import geo_restriction
    app.config["GEO_RESTRICTION_MODE"] = "cloudflare"
    app.config["GEO_TRUST_CF_HEADER"] = False
    called = {}
    monkeypatch.setattr(geo_restriction, "_lookup_country_via_api", lambda ip: called.setdefault("hit", "US"))
    with app.test_request_context("/api/semesters", headers={"CF-IPCountry": "KE"}):
        geo_restriction.enforce_geo_restriction()
    assert called.get("hit") == "US"  # header ignored, API lookup used instead
    app.config["GEO_RESTRICTION_MODE"] = "off"


def test_reset_script_rejects_short_password_and_reads_env(app, monkeypatch):
    import reset_superadmin_password as script
    monkeypatch.setattr("sys.argv", ["reset_superadmin_password.py"])
    monkeypatch.setenv("SUPERADMIN_NEW_PASSWORD", "Short1")
    try:
        script.main(app)
        assert False, "expected exit"
    except SystemExit as exc:
        assert exc.code == 1


# ---- reports in object storage -------------------------------------------------------
class _FakeS3:
    def __init__(self): self.objects = {}
    def upload_fileobj(self, fh, bucket, key, ExtraArgs=None): self.objects[(bucket, key)] = (fh.read(), ExtraArgs)
    def get_object(self, Bucket, Key):
        import io; return {"Body": io.BytesIO(self.objects[(Bucket, Key)][0])}


def test_reports_are_stored_in_s3_and_downloadable_without_local_files(app, monkeypatch, tmp_path):
    import datetime as dt, os
    from app.models import Subscription, SubscriptionPlan, User
    from app.services import media_service
    from app.extensions import db
    fake = _FakeS3()
    monkeypatch.setattr(media_service, "_s3_client", lambda: fake)
    app.config.update(STORAGE_BACKEND="s3", S3_BUCKET="b", UPLOAD_FOLDER=str(tmp_path))
    c = _login(app, "rep-s3@t.io")
    with app.app_context():
        user = User.query.filter_by(email="rep-s3@t.io").first()
        plan = SubscriptionPlan(name="P", price_kes=1, duration_days=30, is_active=True); db.session.add(plan); db.session.flush()
        db.session.add(Subscription(user_id=user.id, plan_id=plan.id, status="active", starts_at=dt.datetime.utcnow(),
                                    expires_at=dt.datetime.utcnow() + dt.timedelta(days=5))); db.session.commit()
    r = _post(c, "POST", "/api/reports", json={"format": "csv", "scope": "semester"})
    assert r.status_code == 201, r.get_json()
    (bucket, key), (_, extra) = next(iter(fake.objects.items()))
    assert key.startswith("reports/") and extra == {"ServerSideEncryption": "AES256"}
    assert not any(f.endswith((".csv", ".pdf")) for _, _, files in os.walk(tmp_path) for f in files)     # nothing left on local disk
    dl = c.get(f"/api/reports/{r.get_json()['report_id']}/download")
    assert dl.status_code == 200 and dl.headers["Content-Type"].startswith("text/csv")
    app.config["STORAGE_BACKEND"] = "local"


def test_huge_path_ids_return_404_not_500(app):
    c = _login(app, "bigid@t.io")
    for url in ("/api/notifications/99999999999999999999", "/api/payments/status/99999999999999999999",
                "/api/decision-engine/priorities/99999999999999999999"):
        assert c.get(url).status_code in (404, 405), url
    assert _post(c, "DELETE", "/api/availability/windows/99999999999999999999").status_code == 404


def test_register_rejects_non_text_fields(app):
    c = app.test_client()
    for body in ({"name": 123, "email": "x@y.io", "password": "Str0ngPass9"}, {"name": "Ok Name", "email": "x@y.io", "password": 12345678},
                 {"name": "N" * 500, "email": "x@y.io", "password": "Str0ngPass9"}):
        assert c.post("/api/auth/register", json=body).status_code == 400

"""The Super Administrator Configuration screen: who may see it, that it never leaks secrets,
and that it spots the real mistakes we hit during deployment."""
import json

import pytest
import requests

from app.extensions import db as _db
from app.models import AuditLog, Role
from app.services import ai_service, config_status, daraja_service, mail_service
from tests.conftest import auth_headers, make_user

URL = "/api/superadmin/configuration"


@pytest.fixture()
def boss(app):
    return make_user(_db, email="owner@example.com", role=Role.SUPERADMIN, is_protected=True)


def _report(client, boss):
    resp = client.get(URL, headers=auth_headers(boss))
    assert resp.status_code == 200
    return resp.get_json()


def _var(report, service, name):
    svc = next(s for s in report["services"] if s["id"] == service)
    return next(v for v in svc["variables"] if v["name"] == name)


def _svc(report, service):
    return next(s for s in report["services"] if s["id"] == service)


# ---- who can see it --------------------------------------------------------------------------

def test_only_the_super_administrator_can_open_it(client, boss):
    assert client.get(URL).status_code == 401
    student = make_user(_db, email="s@example.com")
    admin = make_user(_db, email="a@example.com", role=Role.ADMIN)
    for user in (student, admin):
        assert client.get(URL, headers=auth_headers(user)).status_code == 403
        assert client.post(f"{URL}/check/database", headers=auth_headers(user)).status_code == 403
    assert client.get(URL, headers=auth_headers(boss)).status_code == 200


# ---- secrets never leave the server -----------------------------------------------------------

def test_secret_values_are_never_returned(app, client, boss):
    secrets = {"SECRET_KEY": "sk-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "S3_SECRET_ACCESS_KEY": "s3secretvalue1234567890",
               "S3_ACCESS_KEY_ID": "s3accessid1234567890", "BREVO_API_KEY": "xkeysib-brevo-secret-1234567890",
               "AI_API_KEY": "AIzaSyAIsecretvalue1234567890", "DARAJA_CONSUMER_SECRET": "darajasecretvalue1234567890",
               "DARAJA_PASSKEY": "darajapasskeyvalue1234567890", "SENTRY_DSN": "https://publickey123456@o1.ingest.sentry.io/99",
               "CRON_SECRET": "cronsecretvalue1234567890abcdef"}
    app.config.update(secrets, STORAGE_BACKEND="s3", EMAIL_PROVIDER="brevo_api", DARAJA_CONSUMER_KEY="darajakeyvalue1234567890")
    body = json.dumps(_report(client, boss))
    for name, value in secrets.items():
        assert value not in body, f"{name} leaked"
    assert "darajakeyvalue1234567890" not in body
    # ... but the screen still says they are set
    assert _var(_report(client, boss), "email", "BREVO_API_KEY")["set"] is True
    assert _var(_report(client, boss), "email", "BREVO_API_KEY")["value"] is None


def test_non_secret_values_are_shown(app, client, boss):
    app.config.update(STORAGE_BACKEND="s3", S3_BUCKET="studypulse-files", S3_REGION="auto")
    assert _var(_report(client, boss), "storage", "S3_BUCKET")["value"] == "studypulse-files"


# ---- the mistakes we actually made -------------------------------------------------------------

def test_a_place_name_as_s3_region_is_flagged(app, client, boss):
    app.config.update(STORAGE_BACKEND="s3", S3_REGION="Western Europe (WEUR)",
                      S3_ENDPOINT_URL="https://abc123.r2.cloudflarestorage.com")
    v = _var(_report(client, boss), "storage", "S3_REGION")
    assert v["status"] == "error" and "auto" in v["message"]


def test_r2_region_must_be_auto_and_endpoint_must_have_no_bucket_path(app, client, boss):
    app.config.update(STORAGE_BACKEND="s3", S3_REGION="eu-west-1", S3_ENDPOINT_URL="https://abc123.r2.cloudflarestorage.com/mybucket")
    report = _report(client, boss)
    assert _var(report, "storage", "S3_REGION")["status"] == "error"
    assert _var(report, "storage", "S3_ENDPOINT_URL")["status"] == "error"
    app.config.update(S3_REGION="auto", S3_ENDPOINT_URL="https://abc123.r2.cloudflarestorage.com")
    report = _report(client, boss)
    assert _var(report, "storage", "S3_REGION")["status"] == "ok" and _var(report, "storage", "S3_ENDPOINT_URL")["status"] == "ok"


def test_default_or_free_mail_sender_is_flagged(app, client, boss):
    app.config.update(EMAIL_PROVIDER="brevo_api", BREVO_API_KEY="xkeysib-1234567890abcdef")
    app.config["BREVO_SENDER_EMAIL"] = "no-reply@studypulse.app"
    assert _var(_report(client, boss), "email", "BREVO_SENDER_EMAIL")["status"] == "error"
    app.config["BREVO_SENDER_EMAIL"] = "someone@gmail.com"
    assert _var(_report(client, boss), "email", "BREVO_SENDER_EMAIL")["status"] == "warn"
    app.config["BREVO_SENDER_EMAIL"] = "no-reply@mycollege.ac.ke"
    assert _var(_report(client, boss), "email", "BREVO_SENDER_EMAIL")["status"] == "ok"


def test_a_mistyped_superadmin_email_is_noticed(app, client, boss):
    app.config["SUPERADMIN_EMAIL"] = "owner-typo@example.com"
    v = _var(_report(client, boss), "admin", "SUPERADMIN_EMAIL")
    assert v["status"] == "warn" and "owner@example.com" in v["message"] and "SUPERADMIN_SYNC_EMAIL" in v["message"]
    app.config["SUPERADMIN_EMAIL"] = "owner@example.com"
    assert _var(_report(client, boss), "admin", "SUPERADMIN_EMAIL")["status"] == "ok"


def test_placeholder_values_are_errors(app, client, boss):
    app.config.update(DARAJA_CONSUMER_KEY="realkey1234567890", DARAJA_CALLBACK_SECRET="GENERATE_A_LONG_RANDOM_CALLBACK_SECRET",
                      DARAJA_CALLBACK_URL="https://example.com/api/payments/callback")
    report = _report(client, boss)
    assert _var(report, "daraja", "DARAJA_CALLBACK_SECRET")["status"] == "error"
    assert _var(report, "daraja", "DARAJA_CALLBACK_URL")["status"] == "error"


def test_optional_services_show_off_when_not_switched_on(app, client, boss):
    app.config.update(AI_API_KEY="", DARAJA_CONSUMER_KEY="", SENTRY_DSN="")
    report = _report(client, boss)
    for sid in ("ai", "daraja", "monitoring"):
        assert _svc(report, sid)["status"] == "off", sid


def test_local_storage_in_production_warns_about_lost_files(app, client, boss):
    app.config.update(FLASK_ENV="production", STORAGE_BACKEND="local")
    assert _var(_report(client, boss), "storage", "STORAGE_BACKEND")["status"] == "warn"


def test_summary_counts_add_up(app, client, boss):
    report = _report(client, boss)
    assert sum(report["summary"].values()) == len(report["services"])


def test_report_shows_when_the_scheduled_jobs_last_ran(app, client, boss):
    assert _var(_report(client, boss), "background", "Scheduled jobs (cron)")["status"] == "warn"      # not seen yet
    app.config["CRON_SECRET"] = "c" * 40
    assert client.get(f"/api/internal/cron/{'c' * 40}").status_code == 200
    v = _var(_report(client, boss), "background", "Scheduled jobs (cron)")
    assert v["value"].endswith("minutes ago") and v["status"] in ("ok", "warn")


# ---- live checks ----------------------------------------------------------------------------------

def test_unknown_service_is_404(client, boss):
    assert client.post(f"{URL}/check/nope", headers=auth_headers(boss)).status_code == 404


def test_database_check_and_it_is_audited(client, boss):
    body = client.post(f"{URL}/check/database", headers=auth_headers(boss)).get_json()
    assert body["status"] == "ok" and body["service"] == "database"
    assert AuditLog.query.filter_by(action="config_check").count() == 1


def test_local_storage_check_writes_and_removes_a_file(app, client, boss, tmp_path):
    app.config.update(STORAGE_BACKEND="local", UPLOAD_FOLDER=str(tmp_path), FLASK_ENV="development")
    body = client.post(f"{URL}/check/storage", headers=auth_headers(boss)).get_json()
    assert body["status"] == "ok" and list(tmp_path.iterdir()) == []


class _R:
    def __init__(self, code=200, data=None):
        self.status_code, self._data, self.ok = code, data or {}, code < 400

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(response=self)


def _brevo(monkeypatch, senders, account=200):
    def fake_get(url, **kw):
        return _R(account) if url.endswith("/account") else _R(200, {"senders": senders})
    monkeypatch.setattr(requests, "get", fake_get)


def test_email_check_catches_an_unverified_sender(app, client, boss, monkeypatch):
    app.config.update(EMAIL_PROVIDER="brevo_api", BREVO_API_KEY="xkeysib-1234567890abcdef", BREVO_SENDER_EMAIL="me@mycollege.ac.ke")
    _brevo(monkeypatch, [{"email": "me@mycollege.ac.ke", "active": False}])
    body = client.post(f"{URL}/check/email", headers=auth_headers(boss)).get_json()
    assert body["status"] == "error" and "NOT verified" in body["message"]
    _brevo(monkeypatch, [{"email": "ME@mycollege.ac.ke", "active": True}])
    assert client.post(f"{URL}/check/email", headers=auth_headers(boss)).get_json()["status"] == "ok"
    _brevo(monkeypatch, [{"email": "other@x.com", "active": True}])
    assert client.post(f"{URL}/check/email", headers=auth_headers(boss)).get_json()["status"] == "warn"


def test_email_check_reports_a_rejected_api_key(app, client, boss, monkeypatch):
    app.config.update(EMAIL_PROVIDER="brevo_api", BREVO_API_KEY="xkeysib-1234567890abcdef", BREVO_SENDER_EMAIL="me@mycollege.ac.ke")
    _brevo(monkeypatch, [], account=401)
    body = client.post(f"{URL}/check/email", headers=auth_headers(boss)).get_json()
    assert body["status"] == "error" and "rejected the API key" in body["message"]


def test_test_email_goes_only_to_the_super_administrator(app, client, boss, monkeypatch):
    app.config.update(EMAIL_PROVIDER="brevo_api", BREVO_API_KEY="xkeysib-1234567890abcdef", BREVO_SENDER_EMAIL="me@mycollege.ac.ke")
    _brevo(monkeypatch, [{"email": "me@mycollege.ac.ke", "active": True}])
    sent = []
    monkeypatch.setattr(mail_service, "send_email", lambda to, *a, **k: sent.append(to) or True)
    body = client.post(f"{URL}/check/email", headers=auth_headers(boss),
                       json={"send_test": True, "to": "victim@example.com"}).get_json()
    assert sent == ["owner@example.com"] and body["status"] == "ok"


def test_ai_check_explains_common_failures(app, client, boss, monkeypatch):
    app.config.update(AI_API_KEY="AIzaSyAIsecretvalue1234567890", AI_MODEL="some-model")
    for code, words in ((401, "key was rejected"), (404, "model name or base URL"), (429, "quota")):
        def boom(*a, **k):
            raise requests.HTTPError(response=_R(code))
        monkeypatch.setattr(ai_service, "_call", boom)
        body = client.post(f"{URL}/check/ai", headers=auth_headers(boss)).get_json()
        assert body["status"] == "error" and words in body["message"]
    monkeypatch.setattr(ai_service, "_call", lambda *a, **k: "OK")
    assert client.post(f"{URL}/check/ai", headers=auth_headers(boss)).get_json()["status"] == "ok"


def test_error_messages_never_contain_secret_values(app, client, boss, monkeypatch):
    key = "AIzaSyAIsecretvalue1234567890"
    app.config.update(AI_API_KEY=key, AI_MODEL="some-model")
    monkeypatch.setattr(ai_service, "_call", lambda *a, **k: (_ for _ in ()).throw(RuntimeError(f"bad url ...?key={key}")))
    body = client.post(f"{URL}/check/ai", headers=auth_headers(boss)).get_json()
    assert key not in json.dumps(body) and body["status"] == "error"


def test_daraja_check(app, client, boss, monkeypatch):
    assert client.post(f"{URL}/check/daraja", headers=auth_headers(boss)).get_json()["status"] == "off"
    app.config.update(DARAJA_CONSUMER_KEY="darajakey1234567890", DARAJA_CONSUMER_SECRET="darajasecret1234567890")
    monkeypatch.setattr(daraja_service, "get_access_token", lambda: "token")
    assert client.post(f"{URL}/check/daraja", headers=auth_headers(boss)).get_json()["status"] == "ok"
    def refuse():
        raise daraja_service.DarajaError("Invalid credentials")
    monkeypatch.setattr(daraja_service, "get_access_token", refuse)
    assert client.post(f"{URL}/check/daraja", headers=auth_headers(boss)).get_json()["status"] == "error"


def test_ai_check_lists_the_models_the_key_can_use_when_the_model_is_not_found(app, client, boss, monkeypatch):
    app.config.update(AI_API_KEY="AIzaSyAIsecretvalue1234567890", AI_MODEL="gemini-2.5-flashh",
                      AI_BASE_URL="https://generativelanguage.googleapis.com/v1beta/openai")
    def not_found(*a, **k):
        raise requests.HTTPError(response=_R(404))
    monkeypatch.setattr(ai_service, "_call", not_found)
    monkeypatch.setattr(requests, "get", lambda url, **kw: _R(200, {"data": [{"id": "models/gemini-2.5-flash"}, {"id": "models/gemini-2.5-pro"}]}))
    body = client.post(f"{URL}/check/ai", headers=auth_headers(boss)).get_json()
    assert body["status"] == "error" and "gemini-2.5-flash" in body["message"] and "Did you mean" in body["message"]
    assert "AIzaSyAIsecretvalue1234567890" not in json.dumps(body)

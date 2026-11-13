"""Pieces that make cheap single-service hosting possible: frontend serving, scheduled
jobs over HTTP, chat-style AI providers, database URL forms, in-memory rate limits."""
import re

import pytest
import requests

from app.services import ai_service


# ---- serving the built React app ----------------------------------------------------------------
@pytest.fixture()
def dist(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<html><body>React app</body></html>")
    (tmp_path / "assets" / "app-3f9a.js").write_text("console.log(1)")
    (tmp_path / "sw.js").write_text("// service worker")
    (tmp_path / "favicon.svg").write_text("<svg/>")
    (tmp_path.parent / "secret.txt").write_text("outside the dist folder")
    return tmp_path


@pytest.fixture()
def spa(app, dist):
    from app.static_frontend import register_frontend
    app.config.update(SERVE_FRONTEND=True, FRONTEND_DIST=str(dist))
    assert register_frontend(app) is True
    return app.test_client()


def test_pages_and_assets_are_served_with_the_right_caching(spa):
    home = spa.get("/")
    assert home.status_code == 200 and b"React app" in home.data and home.headers["Cache-Control"] == "no-cache"
    assert "default-src 'self'" in home.headers["Content-Security-Policy"] and "https:" not in re.split(r"[\s;]+", home.headers["Content-Security-Policy"])
    asset = spa.get("/assets/app-3f9a.js")
    assert asset.status_code == 200 and "immutable" in asset.headers["Cache-Control"]
    assert spa.get("/sw.js").headers["Cache-Control"] == "no-cache"


def test_page_routes_fall_back_to_the_app_so_refresh_and_deep_links_work(spa):
    for path in ("/login", "/reset-password", "/exam-lab", "/admin/payments", "/semesters/3/units"):
        r = spa.get(path)
        assert r.status_code == 200 and b"React app" in r.data, path


def test_unknown_api_urls_and_missing_files_are_404_not_the_app(spa):
    r = spa.get("/api/does-not-exist")
    assert r.status_code == 404 and r.is_json
    assert spa.get("/assets/missing.js").status_code == 404
    assert spa.get("/nothing.png").status_code == 404


def test_real_api_routes_still_win_over_the_catch_all(spa):
    assert spa.get("/api/health").status_code == 200
    assert spa.get("/api/auth/me").status_code == 401


@pytest.mark.parametrize("attack", ["/../secret.txt", "/%2e%2e/secret.txt", "/assets/../../secret.txt", "/..%2fsecret.txt"])
def test_path_traversal_cannot_read_files_outside_the_build(spa, attack):
    r = spa.get(attack)
    assert b"outside the dist folder" not in r.data


def test_serving_is_off_unless_enabled_and_built(app, tmp_path):
    from app.static_frontend import register_frontend
    app.config.update(SERVE_FRONTEND=False, FRONTEND_DIST=str(tmp_path))
    assert register_frontend(app) is False
    app.config.update(SERVE_FRONTEND=True, FRONTEND_DIST=str(tmp_path))          # enabled, but no index.html built
    assert register_frontend(app) is False


# ---- scheduled jobs over HTTP ---------------------------------------------------------------------------
SECRET = "cron-secret-0123456789abcdefghij"


def test_cron_endpoint_is_invisible_without_the_right_secret(app):
    c = app.test_client()
    app.config["CRON_SECRET"] = ""
    assert c.get(f"/api/internal/cron/{SECRET}").status_code == 404                 # switched off
    app.config["CRON_SECRET"] = "short"
    assert c.get("/api/internal/cron/short").status_code == 404                     # too weak to count
    app.config["CRON_SECRET"] = SECRET
    assert c.get("/api/internal/cron/wrong-secret-0123456789abcdefg").status_code == 404
    assert c.get(f"/api/internal/cron/{SECRET}").status_code == 200


def test_cron_runs_every_job_and_isolates_failures(app, monkeypatch):
    from app.services import payment_service
    app.config["CRON_SECRET"] = SECRET
    def boom():
        raise RuntimeError("provider exploded")
    monkeypatch.setattr(payment_service, "reconcile_pending_payments", boom)
    body = app.test_client().post(f"/api/internal/cron/{SECRET}").get_json()["ran"]
    assert body["reconcile_payments"] == {"error": "RuntimeError"}
    assert {"expire_stale_payments", "session_reminders", "purge_unverified_and_old_sessions", "drain_email_outbox"} <= set(body)
    assert all("error" not in v for k, v in body.items() if k != "reconcile_payments")     # one failure did not stop the rest


def test_cron_skips_the_embedding_job_unless_configured(app):
    app.config["CRON_SECRET"] = SECRET
    assert "embed_new_passages" not in app.test_client().get(f"/api/internal/cron/{SECRET}").get_json()["ran"]


# ---- AI providers that use the chat format ----------------------------------------------------------------
class Capture:
    def __init__(self, payload): self.payload, self.url, self.body, self.headers = payload, None, None, None
    def post(self, url, headers=None, json=None, timeout=None):
        self.url, self.body, self.headers = url, json, headers
        class R:
            def __init__(s, p): s._p = p
            def raise_for_status(s): pass
            def json(s): return s._p
        return R(self.payload)


@pytest.fixture()
def ai(app):
    app.config.update(AI_API_KEY="k", AI_MODEL="some-model", AI_ENABLED="true", AI_BASE_URL="https://provider.example/v1")
    yield app
    app.config.update(AI_API_KEY="", AI_MODEL="", AI_BASE_URL="", AI_API_STYLE="responses", AI_CHAT_TOKEN_PARAM="max_tokens")


def test_default_style_is_openai_responses_and_unchanged(ai, monkeypatch):
    cap = Capture({"output_text": " hello "}); monkeypatch.setattr(requests, "post", cap.post)
    assert ai_service._call("be brief", "hi", max_output_tokens=50) == "hello"
    assert cap.url == "https://provider.example/v1/responses"
    assert cap.body == {"model": "some-model", "instructions": "be brief", "input": "hi", "max_output_tokens": 50}


def test_chat_style_uses_chat_completions(ai, monkeypatch):
    ai.config["AI_API_STYLE"] = "chat"
    cap = Capture({"choices": [{"message": {"content": " hello from chat "}}]}); monkeypatch.setattr(requests, "post", cap.post)
    assert ai_service._call("be brief", "hi", max_output_tokens=50) == "hello from chat"
    assert cap.url == "https://provider.example/v1/chat/completions"
    assert cap.body["messages"] == [{"role": "system", "content": "be brief"}, {"role": "user", "content": "hi"}]
    assert cap.body["max_tokens"] == 50 and cap.body["model"] == "some-model"
    assert cap.headers["Authorization"] == "Bearer k"


def test_chat_style_token_parameter_can_be_renamed_for_newer_openai_models(ai, monkeypatch):
    ai.config.update(AI_API_STYLE="chat", AI_CHAT_TOKEN_PARAM="max_completion_tokens")
    cap = Capture({"choices": [{"message": {"content": "x"}}]}); monkeypatch.setattr(requests, "post", cap.post)
    ai_service._call("s", "u", max_output_tokens=77)
    assert cap.body["max_completion_tokens"] == 77 and "max_tokens" not in cap.body


@pytest.mark.parametrize("payload,expected", [
    ({"choices": [{"message": {"content": [{"type": "text", "text": "part one "}, {"type": "text", "text": "part two"}]}}]}, "part one part two"),
    ({"choices": []}, ""), ({}, ""), ({"choices": [{"message": {"content": None}}]}, ""),
])
def test_chat_replies_in_odd_shapes_never_crash(ai, monkeypatch, payload, expected):
    ai.config["AI_API_STYLE"] = "chat"
    monkeypatch.setattr(requests, "post", Capture(payload).post)
    assert ai_service._call("s", "u") == expected


def test_judge_and_embeddings_work_through_a_chat_provider(ai, monkeypatch):
    from app.services import semantic_service as sem
    ai.config.update(AI_API_STYLE="chat", AI_EMBEDDING_MODEL="emb")
    seen = []
    def post(url, headers=None, json=None, timeout=None):
        seen.append(url)
        class R:
            status_code = 200
            def raise_for_status(s): pass
            def json(s):
                if url.endswith("/embeddings"):
                    return {"data": [{"index": 0, "embedding": [1.0, 0.0]}]}
                return {"choices": [{"message": {"content": '{"verdict": "correct", "reason": "same idea"}'}}]}
        return R()
    monkeypatch.setattr(requests, "post", post)
    assert sem.judge_answer("q", "ref", "ans")["verdict"] == "correct"
    assert sem.embed(["x"]) == [[1.0, 0.0]]
    assert seen == ["https://provider.example/v1/chat/completions", "https://provider.example/v1/embeddings"]


# ---- database URL forms and the memory rate-limit switch ---------------------------------------------------
@pytest.mark.parametrize("given,expected", [
    ("postgres://u:p@h:5432/d", "postgresql+psycopg2://u:p@h:5432/d"),
    ("postgresql://u:p@h/d?sslmode=require", "postgresql+psycopg2://u:p@h/d?sslmode=require"),
    ("postgresql+psycopg2://u:p@h/d", "postgresql+psycopg2://u:p@h/d"),
    ("sqlite:///:memory:", "sqlite:///:memory:"),
])
def test_database_urls_from_hosting_providers_are_normalised(given, expected):
    from config import normalise_db_url
    assert normalise_db_url(given) == expected


def _production_like(app, **extra):
    settings = dict(TESTING=False, DEBUG=False, SECRET_KEY="a" * 40, JWT_SECRET_KEY="b" * 40, SUPERADMIN_EMAIL="x@y.z",
                    SUPERADMIN_PASSWORD="LongEnoughPassword1", FRONTEND_URL="https://app.example.com",
                    CORS_ORIGINS=["https://app.example.com"], SESSION_COOKIE_SECURE=True, STORAGE_BACKEND="s3",
                    DARAJA_CALLBACK_SECRET="d" * 40, DARAJA_CONSUMER_KEY="", EMAIL_PROVIDER="brevo_api",
                    BREVO_API_KEY="k", BREVO_SENDER_EMAIL="a@b.c", RATELIMIT_STORAGE_URI="memory://",
                    ALLOW_MEMORY_RATELIMIT=True, ALLOW_LOCAL_STORAGE=False)
    settings.update(extra)
    app.config.update(settings)


def test_memory_rate_limits_need_an_explicit_opt_in_in_production(app):
    from app.services.security import validate_production_config
    _production_like(app, ALLOW_MEMORY_RATELIMIT=False)
    with pytest.raises(RuntimeError, match="ALLOW_MEMORY_RATELIMIT"):
        validate_production_config(app)
    _production_like(app, ALLOW_MEMORY_RATELIMIT=True)
    validate_production_config(app)                     # accepted, with a logged warning


def test_local_disk_storage_needs_an_explicit_demo_opt_in(app):
    from app.services.security import validate_production_config
    _production_like(app, STORAGE_BACKEND="local", ALLOW_LOCAL_STORAGE=False)
    with pytest.raises(RuntimeError, match="ALLOW_LOCAL_STORAGE"):
        validate_production_config(app)
    _production_like(app, STORAGE_BACKEND="local", ALLOW_LOCAL_STORAGE=True)
    validate_production_config(app)                     # accepted, with a warning that files vanish on restart


@pytest.mark.parametrize("field,value,message", [
    ("FRONTEND_URL", "http://localhost:5173", "FRONTEND_URL must be an HTTPS URL"),
    ("CORS_ORIGINS", ["http://localhost:5173"], "Localhost CORS origins"),
    ("BREVO_API_KEY", "", "Transactional email is required"),
])
def test_the_errors_a_first_render_deploy_hits_are_clear_and_fixable(app, field, value, message):
    from app.services.security import validate_production_config
    _production_like(app, **{field: value})
    with pytest.raises(RuntimeError, match=message):
        validate_production_config(app)

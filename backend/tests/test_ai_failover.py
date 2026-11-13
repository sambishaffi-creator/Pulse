"""AI fallback chain: primary, then fallback 1, then fallback 2."""
import io
import json

import pytest
import requests

from app.extensions import db as _db
from app.models import PDFUpload, Question
from app.services import ai_service as ai
from app.services import ai_question_service as aq
from app.services import semantic_service as sem
from tests.conftest import auth_headers, make_user
from tests.test_ai_questions import GOOD, NOTES, _Resp, _topic_for
from tests.test_upload_pipeline import _docx_bytes, folders  # noqa: F401
from tests.test_configuration import boss  # noqa: F401  (the Super Administrator fixture)


def _configure(app, fallbacks=2, primary=True):
    cfg = {"AI_ENABLED": "true", "AI_API_KEY": "primary-key-1234567890" if primary else "", "AI_MODEL": "gemini-x" if primary else "",
           "AI_BASE_URL": "https://primary.example.net/v1beta/openai", "AI_API_STYLE": "chat"}
    if fallbacks >= 1:
        cfg.update(AI_FALLBACK_1_NAME="Groq", AI_FALLBACK_1_BASE_URL="https://fb1.example.net/openai/v1",
                   AI_FALLBACK_1_API_KEY="fb1-key-1234567890", AI_FALLBACK_1_MODEL="llama-x")
    if fallbacks >= 2:
        cfg.update(AI_FALLBACK_2_BASE_URL="https://fb2.example.net/v1", AI_FALLBACK_2_API_KEY="fb2-key-1234567890",
                   AI_FALLBACK_2_MODEL="mistral-x", AI_FALLBACK_2_API_STYLE="chat")
    app.config.update(cfg)


@pytest.fixture()
def calls(app, monkeypatch):
    """Records every provider that is asked; `behaviour` maps provider name -> exception or reply text."""
    log, behaviour = [], {}
    def fake(instructions, user_input, *, max_output_tokens=900, timeout=45, provider=None):
        name = provider["name"] if provider else "Primary"
        log.append(name)
        outcome = behaviour.get(name, f"reply from {name}")
        if isinstance(outcome, Exception):
            raise outcome
        return outcome
    monkeypatch.setattr(ai, "_call", fake)
    monkeypatch.setattr(ai, "_sleep", lambda s: None)
    return log, behaviour


# ---- which providers exist ---------------------------------------------------------------------

def test_providers_are_listed_in_order(app):
    _configure(app)
    with app.app_context():
        assert [p["name"] for p in ai.providers()] == ["Primary", "Groq", "Fallback 2"]
        assert ai.enabled() and ai.primary_enabled()


def test_a_fallback_needs_key_model_and_its_own_address(app):
    _configure(app, fallbacks=0)
    app.config.update(AI_FALLBACK_1_API_KEY="k" * 20, AI_FALLBACK_1_MODEL="m")           # no base URL: its key is not sent to the primary
    with app.app_context():
        assert [p["name"] for p in ai.providers()] == ["Primary"]


def test_the_master_switch_turns_every_provider_off(app):
    _configure(app)
    app.config["AI_ENABLED"] = "false"
    with app.app_context():
        assert ai.providers() == [] and not ai.enabled()


def test_a_fallback_alone_keeps_ai_on_but_not_embeddings(app):
    _configure(app, fallbacks=1, primary=False)
    app.config["AI_EMBEDDING_MODEL"] = "embed-x"
    with app.app_context():
        assert ai.enabled() and not ai.primary_enabled() and not sem.embeddings_enabled()


# ---- failing over ----------------------------------------------------------------------------------

def test_the_primary_is_used_when_it_works(app, calls):
    _configure(app); log, _ = calls
    with app.app_context():
        assert ai.call_with_retry("s", "u") == "reply from Primary" and ai.last_provider_name() == "Primary"
    assert log == ["Primary"]


def test_a_rate_limited_primary_falls_back_after_its_retries(app, calls):
    _configure(app); log, behaviour = calls
    behaviour["Primary"] = requests.HTTPError(response=_Resp(429))
    with app.app_context():
        assert ai.call_with_retry("s", "u") == "reply from Groq" and ai.last_provider_name() == "Groq"
    assert log == ["Primary", "Primary", "Groq"]            # two tries on the primary, then the fallback


def test_a_wrong_model_on_the_primary_skips_to_the_fallback_without_retrying(app, calls):
    _configure(app); log, behaviour = calls
    behaviour["Primary"] = requests.HTTPError(response=_Resp(404))
    with app.app_context():
        assert ai.call_with_retry("s", "u") == "reply from Groq"
    assert log == ["Primary", "Groq"]


def test_a_failed_provider_is_skipped_for_a_while_then_tried_again(app, calls, monkeypatch):
    _configure(app); log, behaviour = calls
    clock = {"t": 1000.0}
    monkeypatch.setattr(ai, "_now", lambda: clock["t"])
    behaviour["Primary"] = requests.HTTPError(response=_Resp(429))
    with app.app_context():
        ai.call_with_retry("s", "u"); log.clear()
        ai.call_with_retry("s", "u")
        assert log == ["Groq"]                              # primary is cooling down: not asked again at once
        clock["t"] += 61; behaviour.pop("Primary"); log.clear()
        assert ai.call_with_retry("s", "u") == "reply from Primary" and log == ["Primary"]


def test_the_second_fallback_is_used_when_the_first_also_fails(app, calls):
    _configure(app); log, behaviour = calls
    behaviour["Primary"] = requests.ConnectionError("down")
    behaviour["Groq"] = requests.HTTPError(response=_Resp(503))
    with app.app_context():
        assert ai.call_with_retry("s", "u") == "reply from Fallback 2" and ai.last_provider_name() == "Fallback 2"


def test_when_every_provider_fails_the_last_error_is_raised_with_all_of_them(app, calls):
    _configure(app); log, behaviour = calls
    for name in ("Primary", "Groq", "Fallback 2"):
        behaviour[name] = requests.HTTPError(response=_Resp(404))
    with app.app_context(), pytest.raises(requests.HTTPError) as info:
        ai.call_with_retry("s", "u")
    assert [n for n, _e in info.value.provider_errors] == ["Primary", "Groq", "Fallback 2"]


def test_interactive_features_fail_over_without_waiting(app, calls):
    _configure(app); log, behaviour = calls
    sleeps = []
    ai._sleep = sleeps.append
    behaviour["Primary"] = requests.HTTPError(response=_Resp(429))
    with app.app_context():
        assert ai.ask("s", "u") == "reply from Groq"
    assert sleeps == [] and log == ["Primary", "Groq"]


# ---- the real HTTP request goes to the right place -------------------------------------------------

def test_each_provider_gets_its_own_address_key_model_and_format(app, monkeypatch):
    _configure(app)
    app.config["AI_FALLBACK_2_API_STYLE"] = "responses"
    sent = []
    class Ok:
        def raise_for_status(self): pass
        def json(self): return {"choices": [{"message": {"content": "hi"}}], "output_text": "hi"}
    monkeypatch.setattr(requests, "post", lambda url, headers=None, json=None, timeout=None: sent.append((url, headers, json)) or Ok())
    with app.app_context():
        for p in ai.providers():
            ai._call("sys", "user", provider=p)
    (u0, h0, b0), (u1, h1, b1), (u2, h2, b2) = sent
    assert u0 == "https://primary.example.net/v1beta/openai/chat/completions" and h0["Authorization"] == "Bearer primary-key-1234567890" and b0["model"] == "gemini-x"
    assert u1 == "https://fb1.example.net/openai/v1/chat/completions" and h1["Authorization"] == "Bearer fb1-key-1234567890" and b1["model"] == "llama-x"
    assert u2 == "https://fb2.example.net/v1/responses" and "instructions" in b2 and b2["model"] == "mistral-x"


# ---- how the upload job reacts ---------------------------------------------------------------------------

class _Script:
    def __init__(self, generate):
        self.generate = generate
    def __call__(self, instructions, user_input, **kw):
        if "exam reviewer" in instructions:
            return {"results": [{"id": i, "ok": True} for i in range(10)]}
        if "OWN general knowledge" in instructions:
            return {"questions": []}
        return {"questions": self.generate}


def test_an_upload_still_works_when_the_primary_is_down(app, client, folders, monkeypatch):
    _configure(app, fallbacks=1)
    student = make_user(_db, email="fo-up@example.com"); topic = _topic_for(student)
    good = {**GOOD, "source_quote": "Mitochondria are organelles that generate ATP through cellular respiration"}
    def fake(instructions, user_input, *, max_output_tokens=900, timeout=45, provider=None):
        if provider is None or provider["name"] == "Primary":
            raise requests.HTTPError(response=_Resp(429))
        if "exam reviewer" in instructions:
            return json.dumps({"results": [{"id": i, "ok": True} for i in range(10)]})
        if "OWN general knowledge" in instructions:
            return json.dumps({"questions": []})
        return json.dumps({"questions": [good]})
    monkeypatch.setattr(ai, "_call", fake); monkeypatch.setattr(ai, "_sleep", lambda s: None)
    resp = client.post(f"/api/topics/{topic.id}/upload", headers=auth_headers(student), content_type="multipart/form-data",
                       data={"file": (io.BytesIO(_docx_bytes()), "cells.docx")})
    assert resp.status_code == 201
    assert PDFUpload.query.filter_by(topic_id=topic.id).one().status == "Completed"
    assert Question.query.filter_by(topic_id=topic.id).count() == 1


def test_a_config_error_is_only_permanent_when_every_provider_refused(app, calls):
    _configure(app); log, behaviour = calls
    for name in ("Primary", "Groq", "Fallback 2"):
        behaviour[name] = requests.HTTPError(response=_Resp(404))
    with app.app_context(), pytest.raises(requests.HTTPError) as info:
        ai.call_with_retry("s", "u")
    err = aq._config_error(info.value)
    assert isinstance(err, aq.AIConfigurationError) and "None of the 3" in str(err) and "Groq: HTTP 404" in str(err)
    behaviour["Groq"] = requests.HTTPError(response=_Resp(429))                    # one is only rate limited: worth retrying later
    ai.reset_failover_state()
    with app.app_context(), pytest.raises(requests.HTTPError) as info:
        ai.call_with_retry("s", "u")
    assert aq._config_error(info.value) is None


# ---- the Configuration screen ----------------------------------------------------------------------------

def test_the_configuration_screen_tests_each_provider_and_warns_when_one_is_down(app, client, monkeypatch):
    boss = make_user(_db, email="boss@example.com", role=__import__("app.models", fromlist=["Role"]).Role.SUPERADMIN, is_protected=True)
    _configure(app)
    def fake(instructions, user_input, *, max_output_tokens=900, timeout=45, provider=None):
        if provider["name"] == "Primary":
            raise requests.HTTPError(response=_Resp(401))
        return "OK"
    monkeypatch.setattr(ai, "_call", fake)
    body = client.post("/api/superadmin/configuration/check/ai", headers=auth_headers(boss)).get_json()
    assert body["status"] == "warn" and "keep working on Groq" in body["message"]
    assert [p["ok"] for p in body["details"]["providers"]] == [False, True, True]
    assert "primary-key-1234567890" not in json.dumps(body) and "fb1-key-1234567890" not in json.dumps(body)
    monkeypatch.setattr(ai, "_call", lambda *a, **k: (_ for _ in ()).throw(requests.HTTPError(response=_Resp(401))))
    assert client.post("/api/superadmin/configuration/check/ai", headers=auth_headers(boss)).get_json()["status"] == "error"


def test_the_report_shows_the_order_and_never_the_fallback_keys(app, client):
    boss = make_user(_db, email="boss2@example.com", role=__import__("app.models", fromlist=["Role"]).Role.SUPERADMIN, is_protected=True)
    _configure(app)
    raw = client.get("/api/superadmin/configuration", headers=auth_headers(boss)).get_data(as_text=True)
    report = json.loads(raw)
    ai_svc = next(s for s in report["services"] if s["id"] == "ai")
    assert [p["name"] for p in ai_svc["extra"]["providers"]] == ["Primary", "Groq", "Fallback 2"]
    assert "Providers are tried in this order" in ai_svc["note"]
    for secret in ("primary-key-1234567890", "fb1-key-1234567890", "fb2-key-1234567890"):
        assert secret not in raw


def test_a_half_filled_fallback_is_an_error_and_a_single_provider_gets_a_hint(app, client):
    boss = make_user(_db, email="boss3@example.com", role=__import__("app.models", fromlist=["Role"]).Role.SUPERADMIN, is_protected=True)
    _configure(app, fallbacks=0)
    app.config["AI_FALLBACK_1_API_KEY"] = "fb1-key-1234567890"                       # key only
    ai_svc = next(s for s in client.get("/api/superadmin/configuration", headers=auth_headers(boss)).get_json()["services"] if s["id"] == "ai")
    row = next(v for v in ai_svc["variables"] if v["name"] == "AI_FALLBACK_1_MODEL")
    assert row["status"] == "error" and "together" in row["message"]
    app.config["AI_FALLBACK_1_API_KEY"] = ""
    ai_svc = next(s for s in client.get("/api/superadmin/configuration", headers=auth_headers(boss)).get_json()["services"] if s["id"] == "ai")
    assert "No fallback provider is set" in ai_svc["note"]


def test_production_refuses_a_plain_http_fallback_address(app):
    import pytest
    from app.services.security import validate_production_config
    app.config.update(
        TESTING=False, DEBUG=False, SECRET_KEY="a" * 40, JWT_SECRET_KEY="b" * 40, SUPERADMIN_EMAIL="s@example.com",
        SUPERADMIN_PASSWORD="x" * 16, FRONTEND_URL="https://app.example.com", CORS_ORIGINS=["https://app.example.com"],
        SESSION_COOKIE_SECURE=True, RATELIMIT_STORAGE_URI="redis://r:6379/0", STORAGE_BACKEND="s3",
        DARAJA_CALLBACK_SECRET="c" * 40, EMAIL_REQUIRED_IN_PRODUCTION=False,
        AI_FALLBACK_1_API_KEY="k" * 20, AI_FALLBACK_1_BASE_URL="http://llm.example/v1")
    with pytest.raises(RuntimeError, match="AI_FALLBACK_1_BASE_URL"):
        validate_production_config(app)
    app.config["AI_FALLBACK_1_BASE_URL"] = "https://llm.example/v1"
    validate_production_config(app)


def test_compose_passes_the_fallback_settings_to_the_backend():
    import re
    from pathlib import Path
    compose = (Path(__file__).resolve().parents[2] / "docker-compose.yml").read_text()
    for n in (1, 2):
        for part in ("NAME", "BASE_URL", "API_KEY", "MODEL", "API_STYLE"):
            assert re.search(rf"^\s+AI_FALLBACK_{n}_{part}:", compose, re.M), f"AI_FALLBACK_{n}_{part}"


# ---- Gemini specifics ------------------------------------------------------------------------------------

GEMINI = "https://generativelanguage.googleapis.com/v1beta/openai"


def test_a_gemini_address_always_uses_the_chat_format_even_with_the_default_style(app, monkeypatch):
    # .env.example ships AI_API_STYLE=responses; Gemini has no /responses endpoint (it answers 404).
    app.config.update(AI_ENABLED="true", AI_API_KEY="k" * 20, AI_MODEL="gemini-2.5-flash", AI_BASE_URL=GEMINI, AI_API_STYLE="responses")
    sent = []
    class Ok:
        def raise_for_status(self): pass
        def json(self): return {"choices": [{"message": {"content": "hi"}, "finish_reason": "stop"}]}
    monkeypatch.setattr(requests, "post", lambda url, headers=None, json=None, timeout=None: sent.append((url, json)) or Ok())
    with app.app_context():
        assert ai._call("sys", "user") == "hi"
        assert ai.providers()[0]["style"] == "chat"
    assert sent[0][0] == GEMINI + "/chat/completions"
    assert "messages" in sent[0][1]


def test_a_non_gemini_provider_keeps_the_style_it_was_given(app):
    app.config.update(AI_ENABLED="true", AI_API_KEY="k" * 20, AI_MODEL="gpt-x", AI_BASE_URL="", AI_API_STYLE="responses")
    with app.app_context():
        assert ai.providers()[0]["style"] == "responses"


def test_gemini_gets_room_for_its_thinking_and_a_cut_off_reply_is_logged(app, monkeypatch, caplog):
    app.config.update(AI_ENABLED="true", AI_API_KEY="k" * 20, AI_MODEL="gemini-2.5-flash", AI_BASE_URL=GEMINI, AI_API_STYLE="chat")
    sent = []
    class Cut:
        def raise_for_status(self): pass
        def json(self): return {"choices": [{"message": {"content": ""}, "finish_reason": "length"}]}
    monkeypatch.setattr(requests, "post", lambda url, headers=None, json=None, timeout=None: sent.append(json) or Cut())
    with app.app_context(), caplog.at_level("WARNING"):
        assert ai._call("sys", "user", max_output_tokens=900) == ""
    assert sent[0]["max_tokens"] > 900
    assert "cut its reply off" in caplog.text


def test_json_is_found_inside_chatty_gemini_replies():
    assert ai._json_object('Sure! Here is the JSON:\n```json\n{"a": 1}\n```\nHope this helps') == {"a": 1}
    assert ai._json_object('{"a": 1}') == {"a": 1}
    assert ai._json_object("no json here") is None


# ---- a fourth provider (Fallback 3, e.g. Groq) --------------------------------------------------------------

def _configure_four(app):
    _configure(app, fallbacks=2)
    app.config.update(AI_FALLBACK_3_NAME="Groq", AI_FALLBACK_3_BASE_URL="https://api.groq.com/openai/v1",
                      AI_FALLBACK_3_API_KEY="gsk-fb3-key-1234567890", AI_FALLBACK_3_MODEL="llama-3.3-70b-versatile")


def test_four_providers_are_listed_in_order_and_the_fourth_needs_its_own_address(app):
    _configure_four(app)
    with app.app_context():
        assert [p["name"] for p in ai.providers()] == ["Primary", "Groq", "Fallback 2", "Groq"]
    app.config["AI_FALLBACK_3_BASE_URL"] = ""
    with app.app_context():
        assert len(ai.providers()) == 3                      # no address: its key is never sent anywhere else


def test_the_fourth_provider_answers_when_the_first_three_are_down(app, calls):
    log, behaviour = calls
    _configure_four(app)
    # "Groq" is both fallback 1 and fallback 3 in this setup, so give the fourth its own name
    app.config["AI_FALLBACK_3_NAME"] = "Groq-fast"
    for name in ("Primary", "Groq", "Fallback 2"):
        behaviour[name] = requests.ConnectionError("down")
    with app.app_context():
        assert ai.call_with_retry("s", "u") == "reply from Groq-fast" and ai.last_provider_name() == "Groq-fast"
    assert log[-1] == "Groq-fast" and "Primary" in log


def test_the_fourth_providers_key_is_hidden_on_the_admin_page(app, client, boss):
    from tests.test_configuration import _report
    _configure_four(app)
    body = json.dumps(_report(client, boss))
    assert "gsk-fb3-key-1234567890" not in body
    assert "AI_FALLBACK_3_API_KEY" in body                    # the screen lists it (as set / not set), just never its value


# ---- embeddings count against the daily AI budget ----------------------------------------------------------

def test_embeddings_stop_when_the_daily_ai_budget_is_used_up(app, monkeypatch):
    from app.services import throttle
    app.config.update(AI_ENABLED="true", AI_API_KEY="k" * 20, AI_MODEL="m", AI_BASE_URL="https://primary.example.net/v1",
                      AI_API_STYLE="chat", AI_EMBEDDING_MODEL="embed-x", AI_DAILY_CALL_LIMIT=2, AI_DAILY_CALLS_PER_USER=0)
    sent = []
    class Ok:
        def raise_for_status(self): pass
        def json(self): return {"data": [{"index": 0, "embedding": [0.1, 0.2]}]}
    monkeypatch.setattr(requests, "post", lambda *a, **k: sent.append(1) or Ok())
    with app.app_context():
        throttle.clear("ai-global-day", "all", "2 per day")
        results = [sem.embed(["hello"]) for _ in range(4)]
    assert len(sent) == 2 and results[2] is None and results[3] is None


# ---- an upload never just fails because the AI was down ---------------------------------------------------

def test_ai_failure_is_retried_but_the_last_attempt_uses_the_rule_based_questions(app, monkeypatch):
    from types import SimpleNamespace
    from app import tasks
    from app.services import ai_question_service as aq
    _configure(app)
    app.config.update(QUESTION_ENGINE="ai", QUESTION_FALLBACK_TO_RULES=False)
    def broken(*a, **k): raise aq.AIGenerationError("every provider is down")
    monkeypatch.setattr(aq, "generate_ai_questions", broken)
    topic = SimpleNamespace(topic_name="Cells", unit=SimpleNamespace(unit_name="Biology"))
    with app.app_context():
        with pytest.raises(aq.AIGenerationError):                      # early attempts: raise, so the task retries later
            tasks._generate_candidates(topic, NOTES, NOTES, {}, [], last_attempt=False)
        candidates, engine, _ = tasks._generate_candidates(topic, NOTES, NOTES, {}, [], last_attempt=True)
    assert engine == "rules"                                          # last attempt: something useful, not a failed upload

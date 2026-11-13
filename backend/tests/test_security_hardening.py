"""Regression tests for security-critical StudyPulse behavior."""
import json

from app.services.security import hash_reset_token, validate_academic_upload
from tests.conftest import make_user, auth_headers


def test_login_uses_httponly_cookie_and_does_not_return_jwt(client, student_user):
    resp = client.post("/api/auth/login", json={"email": student_user.email, "password": "Passw0rd"})
    assert resp.status_code == 200
    body = json.loads(resp.data)
    assert "token" not in body
    cookies = resp.headers.getlist("Set-Cookie")
    assert any("sp_access=" in c and "HttpOnly" in c for c in cookies)
    assert any("sp_csrf=" in c for c in cookies)


def test_cookie_auth_requires_csrf_for_state_change(client, student_user):
    resp = client.post("/api/auth/login", json={"email": student_user.email, "password": "Passw0rd"})
    assert resp.status_code == 200
    # The cookie is present in the test client's cookie jar. Deliberately do
    # not send X-CSRF-Token.
    resp = client.post("/api/auth/logout")
    assert resp.status_code == 403


def test_reset_tokens_are_stored_hashed_and_never_returned(client, student_user, db, monkeypatch):
    captured = {}
    def fake_send(email, name, token):
        captured["token"] = token
        return True
    monkeypatch.setattr("app.routes.auth.send_password_reset_email", fake_send)
    resp = client.post("/api/auth/reset-password/request", json={"email": student_user.email})
    assert resp.status_code == 200
    body = json.loads(resp.data)
    assert "demo_reset_token" not in body
    token = captured["token"]
    db.session.refresh(student_user)
    assert student_user.reset_token == hash_reset_token(token)
    assert student_user.reset_token != token


def test_upload_signature_rejects_renamed_file(client, student_user):
    import io
    from werkzeug.datastructures import FileStorage
    fake_pdf = FileStorage(stream=io.BytesIO(b"not a pdf"), filename="notes.pdf", content_type="application/pdf")
    ok, _ = validate_academic_upload(fake_pdf, {"pdf"}, 1024 * 1024)
    assert not ok


def test_bearer_clients_remain_csrf_free(client, student_user):
    resp = client.get("/api/auth/me", headers=auth_headers(student_user))
    assert resp.status_code == 200


def test_ai_settings_come_from_flask_config(app):
    from app.services import ai_service
    app.config.update(AI_API_KEY="k", AI_ENABLED="true", AI_BASE_URL="https://llm.example/v1/", AI_MODEL="m1")
    with app.test_request_context():
        assert ai_service.enabled() is True
        assert ai_service._endpoint() == "https://llm.example/v1/responses"
        assert ai_service._model() == "m1"
        app.config["AI_ENABLED"] = "false"
        assert ai_service.enabled() is False
        app.config.update(AI_ENABLED="true", AI_API_KEY="")
        assert ai_service.enabled() is False


def test_production_rejects_plain_http_ai_gateway(app):
    from app.services.security import validate_production_config
    app.config.update(TESTING=False, DEBUG=False, AI_API_KEY="k", AI_BASE_URL="http://llm.example/v1")
    # Earlier production checks fail first for a test app, so exercise the
    # AI rule directly by satisfying them.
    app.config.update(
        SECRET_KEY="a" * 40, JWT_SECRET_KEY="b" * 40, SUPERADMIN_EMAIL="s@example.com",
        SUPERADMIN_PASSWORD="x" * 16, FRONTEND_URL="https://app.example.com",
        CORS_ORIGINS=["https://app.example.com"], SESSION_COOKIE_SECURE=True,
        RATELIMIT_STORAGE_URI="redis://r:6379/0", STORAGE_BACKEND="s3",
        DARAJA_CALLBACK_SECRET="c" * 40, EMAIL_REQUIRED_IN_PRODUCTION=False,
    )
    import pytest
    with pytest.raises(RuntimeError, match="AI_BASE_URL"):
        validate_production_config(app)
    app.config["AI_BASE_URL"] = "https://llm.example/v1"
    validate_production_config(app)  # now passes

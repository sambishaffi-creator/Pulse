"""render.yaml must describe an app that actually starts in production mode, with almost no typing."""
import os
import subprocess
import sys
import textwrap

import pytest
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BLUEPRINT = os.path.join(ROOT, "render.yaml")
pytestmark = pytest.mark.skipif(not os.path.exists(BLUEPRINT), reason="render.yaml not in this checkout")

# Acts like Render: fills generated secrets, the database address, and the variables Render itself
# supplies at run time (RENDER_EXTERNAL_URL). Only the two values the Blueprint asks a person for are typed.
BOOT = textwrap.dedent('''
    import os, sys, yaml, secrets
    sys.path.insert(0, os.path.join(sys.argv[1], "backend"))
    spec = yaml.safe_load(open(os.path.join(sys.argv[1], "render.yaml")))["services"][0]["envVars"]
    typed_by_the_owner = {"SUPERADMIN_EMAIL": "owner@example.com", "SUPERADMIN_PASSWORD": "A-long-owner-passw0rd!"}
    for e in spec:
        if "value" in e: os.environ[e["key"]] = str(e["value"])
        elif e.get("generateValue"): os.environ[e["key"]] = secrets.token_urlsafe(32)
        elif "fromDatabase" in e: os.environ[e["key"]] = "postgresql://studypulse:pw@dpg-abc123-a/studypulse"
        elif e["key"] in typed_by_the_owner: os.environ[e["key"]] = typed_by_the_owner[e["key"]]
    os.environ["RENDER_EXTERNAL_URL"] = "https://studypulse-x1y2.onrender.com"      # Render sets this itself
    os.environ["PORT"] = "10000"
    if os.environ.get("DROP"): os.environ.pop(os.environ["DROP"], None)
    from app import create_app
    app = create_app("production")
    print("BOOTED", app.config["SQLALCHEMY_DATABASE_URI"].split("://")[0], app.config["FRONTEND_URL"], app.config["CORS_ORIGINS"])
''')


def boot(drop=None, hide_render_url=False):
    env = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "/tmp")}
    if drop:
        env["DROP"] = drop
    script = BOOT.replace('os.environ["RENDER_EXTERNAL_URL"] = "https://studypulse-x1y2.onrender.com"',
                          'pass' if hide_render_url else 'os.environ["RENDER_EXTERNAL_URL"] = "https://studypulse-x1y2.onrender.com"')
    return subprocess.run([sys.executable, "-c", script, ROOT], env=env, capture_output=True, text=True, timeout=120)


def spec():
    return yaml.safe_load(open(BLUEPRINT))


def test_first_deploy_boots_with_only_the_admin_login_typed():
    done = boot()
    assert "BOOTED postgresql+psycopg2 https://studypulse-x1y2.onrender.com ['https://studypulse-x1y2.onrender.com']" in done.stdout, done.stderr[-700:]


def test_the_only_things_a_person_is_asked_to_type_are_the_admin_email_and_password():
    asked = [e["key"] for e in spec()["services"][0]["envVars"] if e.get("sync") is False]
    assert sorted(asked) == ["SUPERADMIN_EMAIL", "SUPERADMIN_PASSWORD"]


def test_database_is_created_and_connected_by_the_blueprint():
    s = spec()
    db_name = s["databases"][0]["name"]
    wired = next(e for e in s["services"][0]["envVars"] if e["key"] == "DATABASE_URL")
    assert wired["fromDatabase"] == {"name": db_name, "property": "connectionString"}
    assert s["databases"][0]["region"] == s["services"][0]["region"]          # different regions would make the link fail


def test_every_secret_the_app_insists_on_is_generated_not_typed():
    env = {e["key"]: e for e in spec()["services"][0]["envVars"]}
    for key in ("SECRET_KEY", "JWT_SECRET_KEY", "DARAJA_CALLBACK_SECRET", "CRON_SECRET"):
        assert env[key].get("generateValue") is True, key


def test_blueprint_never_contains_a_real_looking_secret():
    text = open(BLUEPRINT).read()
    for needle in ("sk-", "AKIA", "-----BEGIN", "xoxb-"):
        assert needle not in text
    for e in spec()["services"][0]["envVars"]:
        if any(w in e["key"] for w in ("KEY", "SECRET", "PASSWORD", "PASSKEY")) and "value" in e:
            assert e["value"] in ("", "true", "false"), f"{e['key']} must not carry a typed-in secret"


def test_the_demo_defaults_are_declared_loudly():
    text = open(BLUEPRINT).read()
    assert "DEMO DEFAULTS" in text and "WIPES" in text and "30 days" in text


def test_without_render_telling_the_app_its_address_the_https_rule_still_protects_you():
    done = boot(hide_render_url=True)
    assert "BOOTED" not in done.stdout and "FRONTEND_URL must be an HTTPS URL" in done.stderr


def test_blueprint_needs_the_single_process_switch():
    done = boot(drop="ALLOW_MEMORY_RATELIMIT")
    assert "BOOTED" not in done.stdout and "ALLOW_MEMORY_RATELIMIT" in done.stderr


# ---- the address the app uses for itself -------------------------------------------------------------
@pytest.mark.parametrize("env,expected", [
    ({"FRONTEND_URL": "https://mine.example.com/", "RENDER_EXTERNAL_URL": "https://x.onrender.com"}, "https://mine.example.com"),
    ({"RENDER_EXTERNAL_URL": "https://x.onrender.com"}, "https://x.onrender.com"),
    ({}, "http://localhost:5173"),
])
def test_site_address_prefers_the_explicit_setting_then_renders_own_then_local(monkeypatch, env, expected):
    from config import public_site_url
    for key in ("FRONTEND_URL", "RENDER_EXTERNAL_URL"):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    assert public_site_url() == expected

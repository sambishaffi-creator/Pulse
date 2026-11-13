"""Guards against deployment-config drift (settings the app needs but compose never passes)."""
import os
import re
import pytest
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
COMPOSE = os.path.join(ROOT, "docker-compose.yml")

pytestmark = pytest.mark.skipif(not os.path.exists(COMPOSE), reason="compose file not in this checkout")


def test_compose_is_valid_and_has_no_stray_volumes():
    data = yaml.safe_load(open(COMPOSE))
    assert set(data["volumes"]) == {"pgdata", "redisdata", "uploads", "backupdata", "dbbackups", "caddydata"}


@pytest.mark.parametrize("name", [
    "DARAJA_CALLBACK_SECRET",     # without it every Safaricom callback is rejected
    "DARAJA_CALLBACK_ALLOWED_IPS", "TRUST_PROXY_HOPS", "APP_TIMEZONE", "GEO_TRUST_CF_HEADER",
    "AI_API_KEY", "AI_ENABLED", "AI_MODEL", "AI_BASE_URL", "AI_EMBEDDING_MODEL", "AI_API_STYLE", "CRON_SECRET",
])
def test_required_settings_are_passed_to_the_backend(name):
    assert re.search(rf"^\s+{name}:", open(COMPOSE).read(), re.M), f"{name} is not passed through docker-compose.yml"


def test_trust_proxy_hops_defaults_to_one():
    assert "TRUST_PROXY_HOPS: ${TRUST_PROXY_HOPS:-1}" in open(COMPOSE).read()


def test_production_refuses_daraja_without_callback_secret(app):
    from app.services.security import validate_production_config
    app.config.update(TESTING=False, DEBUG=False, SECRET_KEY="a" * 40, JWT_SECRET_KEY="b" * 40,
                      SUPERADMIN_EMAIL="x@y.z", SUPERADMIN_PASSWORD="LongEnoughPassword1",
                      FRONTEND_URL="https://app.example.com", DARAJA_CONSUMER_KEY="key", DARAJA_CALLBACK_SECRET="short")
    with pytest.raises(RuntimeError, match="DARAJA_CALLBACK_SECRET"):
        validate_production_config(app)


def _compose():
    return yaml.safe_load(open(COMPOSE))


def test_compose_defaults_to_production():
    assert "FLASK_ENV: ${FLASK_ENV:-production}" in open(COMPOSE).read()


def test_beat_runs_in_exactly_one_service():
    services = _compose()["services"]
    with_beat = [n for n, s in services.items() if "beat" in " ".join(map(str, s.get("command", [])))]
    assert with_beat == ["beat"]
    assert "--beat" not in " ".join(services["worker"]["command"])


def test_database_backups_are_isolated_from_the_web_and_worker_containers():
    services = _compose()["services"]
    mounting_dbbackups = [n for n, s in services.items() if any(str(v).startswith("dbbackups:") for v in s.get("volumes", []))]
    assert mounting_dbbackups == ["backup"]


def test_redis_password_is_not_on_the_command_line():
    cmd = " ".join(_compose()["services"]["redis"]["command"])
    assert "--requirepass" not in cmd and "requirepass" in cmd and "$$REDIS_PASSWORD" in cmd


def test_csp_does_not_allow_arbitrary_https_origins():
    nginx = open(os.path.join(ROOT, "frontend", "nginx.conf")).read()
    csp = re.search(r"Content-Security-Policy \"([^\"]+)\"", nginx).group(1)
    assert "connect-src 'self';" in csp                      # the page may only talk to its own server
    # no blanket "https:" / "*" permission anywhere; the only outside hosts are the two image hosts for profile photos
    sources = re.split(r"[\s;]+", csp)
    assert "https:" not in sources and "*" not in sources and "http:" not in sources
    outside = {tok for tok in sources if tok.startswith("https://")}
    assert outside == {"https://res.cloudinary.com", "https://*.amazonaws.com"}
    assert not re.search(r"(script|connect|default|frame)-src[^;]*https://", csp)   # and only for images


def test_callback_location_is_not_access_logged():
    nginx = open(os.path.join(ROOT, "frontend", "nginx.conf")).read()
    block = nginx[nginx.index("location /api/payments/callback/"):]
    assert "access_log off;" in block.split("}")[0]


def test_container_start_uses_locked_startup_script():
    assert "python startup.py" in open(os.path.join(ROOT, "backend", "Dockerfile")).read()


# ---- the local-development template must actually let `docker compose up` start -----------------------
def _read_env_file(path):
    values = {}
    for line in open(path):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip()
    return values


def test_local_template_supplies_every_variable_compose_insists_on():
    local = _read_env_file(os.path.join(ROOT, ".env.local.example"))
    required = set(re.findall(r"\$\{([A-Z_0-9]+):\?", open(COMPOSE).read()))
    missing = sorted(k for k in required if not local.get(k))
    assert missing == [], f".env.local.example leaves compose-required variables empty: {missing}"
    assert local["FLASK_ENV"] == "development"


def test_no_variable_belonging_to_an_optional_profile_is_mandatory():
    # Compose reads every service's settings even when its profile is off, so a required
    # variable on an optional service breaks `docker compose up` for everyone.
    data = _compose()
    for name, service in data["services"].items():
        if service.get("profiles"):
            assert ":?" not in yaml.safe_dump(service), f"service '{name}' (profile-only) has a mandatory variable"


def test_local_template_boots_the_backend_in_development_mode_but_not_production():
    import subprocess, sys, textwrap
    script = textwrap.dedent('''
        import os, sys
        root = sys.argv[1]; mode = sys.argv[2]
        sys.path.insert(0, os.path.join(root, "backend"))
        for line in open(os.path.join(root, ".env.local.example")):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("="); os.environ[k.strip()] = v.strip()
        os.environ["FLASK_ENV"] = mode
        from app import create_app
        create_app(mode); print("BOOTED")
    ''')
    env = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "/tmp")}
    dev = subprocess.run([sys.executable, "-c", script, ROOT, "development"], env=env, capture_output=True, text=True, timeout=120)
    assert "BOOTED" in dev.stdout, dev.stderr[-500:]
    prod = subprocess.run([sys.executable, "-c", script, ROOT, "production"], env=env, capture_output=True, text=True, timeout=120)
    assert "BOOTED" not in prod.stdout and "HTTPS" in prod.stderr or "production" in prod.stderr.lower()   # these values must never pass as production

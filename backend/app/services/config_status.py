"""Super Administrator configuration checker.

Two parts:

  build_report(app)            Looks at every setting StudyPulse needs and says whether it is set and whether the
                               value looks right. It makes NO network calls, so it is instant and free.
  run_check(app, service_id)   A live test of one service (database, storage, e-mail, AI, M-Pesa, Sentry): it really
                               talks to the service. Run on demand, because some tests use a little AI quota.

Secrets are never returned: a secret setting only reports "set / not set" and whether it looks valid. Every text that
leaves this module is passed through _redact() so an error message from a provider cannot leak a key.
"""
import os
import re
import time
import uuid
from urllib.parse import urlparse

from app.utils.time_utils import utcnow

OK, WARN, ERROR, OFF = "ok", "warn", "error", "off"
_RANK = {ERROR: 3, WARN: 2, OK: 1, OFF: 0}

_PLACEHOLDER = re.compile(
    r"(GENERATE_A|CHANGE_?ME|REPLACE_?ME|PASTE_|YOUR[-_ ]?(KEY|SECRET|PASSWORD|TOKEN)|example\.com|^changeme$|^password$)", re.I)
_FREE_MAIL = {"gmail.com", "googlemail.com", "yahoo.com", "outlook.com", "hotmail.com", "live.com", "icloud.com"}
DEFAULT_BREVO_SENDER = "no-reply@studypulse.app"
_SECRET_NAMES = (
    "SECRET_KEY", "JWT_SECRET_KEY", "SUPERADMIN_PASSWORD", "DATABASE_URL", "POSTGRES_PASSWORD", "S3_ACCESS_KEY_ID",
    "S3_SECRET_ACCESS_KEY", "CLOUDINARY_API_KEY", "CLOUDINARY_API_SECRET", "BREVO_API_KEY", "MAIL_PASSWORD",
    "AI_API_KEY", "AI_FALLBACK_1_API_KEY", "AI_FALLBACK_2_API_KEY", "AI_FALLBACK_3_API_KEY", "DARAJA_CONSUMER_KEY", "DARAJA_CONSUMER_SECRET", "DARAJA_PASSKEY", "DARAJA_CALLBACK_SECRET",
    "CRON_SECRET", "SENTRY_DSN", "VPN_CHECK_API_KEY", "CELERY_BROKER_URL", "CELERY_RESULT_BACKEND",
)


class _Ctx:
    def __init__(self, app):
        self.app = app

    _ALIASES = {"DATABASE_URL": "SQLALCHEMY_DATABASE_URI"}

    def get(self, name, default=""):
        value = self.app.config.get(self._ALIASES.get(name, name)) or self.app.config.get(name)
        if value in (None, ""):
            value = os.environ.get(name, default)
        return "" if value is None else str(value).strip()

    def flag(self, name):
        return self.get(name).lower() in {"1", "true", "yes", "on"}

    @property
    def production(self):
        return self.get("FLASK_ENV", "production").lower() == "production"


def _redact(ctx, text):
    text = str(text or "")
    for name in _SECRET_NAMES:
        value = ctx.get(name)
        if value and len(value) >= 6:
            text = text.replace(value, "***")
    return text[:400]


def _looks_placeholder(value):
    return not value or bool(_PLACEHOLDER.search(value))


def _var(ctx, name, *, required=False, secret=False, check=None, display=None, where="", missing=None, placeholder_check=True):
    """One setting. `required` -> error when missing; `missing` overrides the status used when it is not set."""
    value = ctx.get(name)
    placeholder = placeholder_check and bool(value) and _looks_placeholder(value)
    is_set = bool(value) and not placeholder
    status, message = OK, "Set."
    if placeholder:
        status, message = ERROR, "Still the example/placeholder text. Replace it with a real value."
    elif not value:
        status = missing or (ERROR if required else OFF)
        message = "Required but not set." if status == ERROR else ("Not set." if status == OFF else "Not set (recommended).")
    elif check:
        status, message = check(value)
    shown = None
    if value and not placeholder:
        shown = display(value) if display else (None if secret else value[:140])
    return {"name": name, "set": is_set, "secret": secret, "required": required, "value": shown,
            "status": status, "message": message, "where": where}


def _host(value):
    try:
        return urlparse(value).hostname or value[:40]
    except ValueError:
        return value[:40]


def _scheme(value):
    return value.split(":", 1)[0] if ":" in value else "set"


def _service(sid, name, description, variables, *, optional=False, trigger=None, can_test=False, note="", extra=None):
    status = max(variables, key=lambda v: _RANK[v["status"]])["status"] if variables else OFF
    if optional and trigger and not any(v["name"] == trigger and v["set"] for v in variables):
        # The feature is not switched on, so its other settings are not problems.
        status = OFF
        for v in variables:
            v["status"] = OFF if v["status"] in (ERROR, WARN) else v["status"]
    problems = [v for v in variables if v["status"] in (ERROR, WARN)]
    if status == OFF:
        summary = "Not configured (optional)." if optional else "Nothing to configure."
    elif problems:
        summary = f"{len([v for v in problems if v['status'] == ERROR])} error(s), {len([v for v in problems if v['status'] == WARN])} warning(s)."
    else:
        summary = "Settings look correct."
    return {"id": sid, "name": name, "description": description, "status": status, "summary": summary,
            "variables": variables, "can_test": can_test, "note": note, "extra": extra or {}, "optional": optional}


# ---------------------------------------------------------------------------
# The report (no network calls)
# ---------------------------------------------------------------------------

def _core(ctx):
    prod = ctx.production

    def long_secret(v):
        return (OK, "Looks long enough.") if len(v) >= 32 else (WARN, "Shorter than 32 characters; use a longer random value.")

    def https_url(v):
        if prod and not v.startswith("https://"):
            return ERROR, "Must start with https:// in production."
        return OK, "Looks right."

    def cookie(v):
        return (WARN, "Should be true in production (cookies only over HTTPS).") if prod and v.lower() != "true" else (OK, "Looks right.")

    def limiter(v):
        if v.startswith("memory://"):
            return (WARN, "Rate limits are kept in memory: they reset on restart and only work for one server process.") if prod \
                else (OK, "In-memory limits (fine for local use).")
        return OK, "Shared rate-limit store."

    return _service("core", "Core and security", "Keys that protect logins and the website address.", [
        _var(ctx, "FLASK_ENV", display=lambda v: v, where="Render: set by render.yaml"),
        _var(ctx, "SECRET_KEY", required=True, secret=True, check=long_secret, where="Render: generated by render.yaml"),
        _var(ctx, "JWT_SECRET_KEY", required=True, secret=True, check=long_secret, where="Render: generated by render.yaml"),
        _var(ctx, "FRONTEND_URL", required=True, check=https_url, where="Your site address, e.g. https://yourapp.onrender.com"),
        _var(ctx, "CORS_ORIGINS", where="Same as FRONTEND_URL (comma separated)"),
        _var(ctx, "SESSION_COOKIE_SECURE", check=cookie, display=lambda v: v),
        _var(ctx, "RATELIMIT_STORAGE_URI", check=limiter, display=_scheme, where="Redis address (rediss://...) for several servers"),
    ])


def _database(ctx):
    def db_url(v):
        if v.startswith("sqlite"):
            return (ERROR, "SQLite is for local development only. Use PostgreSQL in production.") if ctx.production \
                else (OK, "SQLite (local development).")
        return OK, "PostgreSQL."

    return _service("database", "Database", "Where all accounts, notes and questions are stored.", [
        _var(ctx, "DATABASE_URL", required=True, secret=True, check=db_url, display=_scheme,
             where="Render: filled in automatically from the studypulse-db database"),
    ], can_test=True, note="The free Render database is deleted about 30 days after creation.")


def _admin(ctx):
    from app.models import User

    def email_matches(v):
        try:
            admin = User.query.filter_by(is_protected=True).first()
        except Exception:                                        # database not reachable: the database test says so
            return OK, "Set."
        if admin and admin.email.lower() != v.lower():
            return WARN, (f"The existing Super Administrator uses {admin.email}. Changing this setting does not change "
                          f"that account; set SUPERADMIN_SYNC_EMAIL=true once to correct it.")
        return OK, "Matches the Super Administrator account."

    def password(v):
        return (OK, "Looks strong enough.") if len(v) >= 12 else (WARN, "Shorter than 12 characters.")

    def sync(v):
        return (WARN, "Remove this setting now; it is only for a one-time correction.") if v.lower() in {"1", "true", "yes"} else (OK, "Off.")

    return _service("admin", "Super Administrator account", "The protected owner account created on first start.", [
        _var(ctx, "SUPERADMIN_EMAIL", required=True, check=email_matches, placeholder_check=False, where="The e-mail you log in with"),
        _var(ctx, "SUPERADMIN_PASSWORD", required=True, secret=True, check=password, where="Only used when the account is first created"),
        _var(ctx, "SUPERADMIN_SYNC_EMAIL", check=sync, display=lambda v: v),
    ])


def _storage(ctx):
    backend = ctx.get("STORAGE_BACKEND", "local").lower() or "local"

    def backend_check(v):
        if v.lower() == "local":
            if ctx.production:
                return WARN, "Files are saved on the server's own disk and are LOST when it redeploys (Render free). Use s3 or cloudinary."
            return OK, "Local disk (development)."
        if v.lower() in {"s3", "cloudinary"}:
            return OK, "Remote storage."
        return ERROR, "Must be local, s3 or cloudinary."

    def region(v):
        endpoint = ctx.get("S3_ENDPOINT_URL")
        if "cloudflarestorage.com" in endpoint and v != "auto":
            return ERROR, "For Cloudflare R2 this must be exactly: auto"
        if v != "auto" and not re.fullmatch(r"[a-z]{2}(-[a-z0-9]+)+-\d", v):
            return ERROR, "Not a valid region name (examples: us-east-1, eu-west-1, auto). A place name such as 'Western Europe' breaks uploads."
        return OK, "Looks right."

    def endpoint(v):
        parsed = urlparse(v)
        if parsed.scheme != "https":
            return ERROR, "Must start with https://"
        if parsed.path not in ("", "/"):
            return ERROR, "Must be only the account address, with no bucket name or path after it."
        return OK, "Looks right."

    variables = [_var(ctx, "STORAGE_BACKEND", check=backend_check, display=lambda v: v)]
    if backend == "s3":
        variables += [
            _var(ctx, "S3_BUCKET", required=True, where="The bucket name you chose in Cloudflare R2 / AWS"),
            _var(ctx, "S3_REGION", required=True, check=region, where="Cloudflare R2: auto"),
            _var(ctx, "S3_ENDPOINT_URL", check=endpoint, display=lambda v: v, where="R2: https://<ACCOUNT_ID>.r2.cloudflarestorage.com"),
            _var(ctx, "S3_ACCESS_KEY_ID", required=True, secret=True, where="From your R2/S3 API token"),
            _var(ctx, "S3_SECRET_ACCESS_KEY", required=True, secret=True, where="Shown only once when the token is created"),
        ]
    elif backend == "cloudinary":
        variables += [
            _var(ctx, "CLOUDINARY_CLOUD_NAME", required=True, where="Cloudinary dashboard"),
            _var(ctx, "CLOUDINARY_API_KEY", required=True, secret=True, where="Cloudinary dashboard"),
            _var(ctx, "CLOUDINARY_API_SECRET", required=True, secret=True, where="Cloudinary dashboard"),
        ]
    return _service("storage", "File storage", "Where uploaded notes, avatars and reports are kept.", variables, can_test=True)


def _email(ctx):
    provider = (ctx.get("EMAIL_PROVIDER", "smtp") or "smtp").lower()

    def provider_check(v):
        if v.lower() in {"brevo_api", "smtp"}:
            return OK, "Looks right."
        return ERROR, "Must be brevo_api or smtp."

    def required_in_prod(v):
        if ctx.production and v.lower() != "true":
            return WARN, "Off: students can register without verifying their e-mail. Turn it on once e-mail works."
        return OK, "Students must verify their e-mail."

    def sender(v):
        if v.lower() == DEFAULT_BREVO_SENDER:
            return ERROR, "Still the built-in default. Brevo rejects mail from a sender it has not verified."
        if v.split("@")[-1].lower() in _FREE_MAIL:
            return WARN, "A free address (Gmail etc.): Brevo may reject it, or it may land in spam. Authenticate your own domain for real use."
        return OK, "Looks right. Use the Test button to confirm Brevo has verified it."

    variables = [
        _var(ctx, "EMAIL_PROVIDER", check=provider_check, display=lambda v: v),
        _var(ctx, "EMAIL_REQUIRED_IN_PRODUCTION", check=required_in_prod, display=lambda v: v),
    ]
    if provider == "brevo_api":
        variables += [
            _var(ctx, "BREVO_API_KEY", required=True, secret=True, where="Brevo > SMTP & API > API keys"),
            _var(ctx, "BREVO_SENDER_EMAIL", required=True, check=sender, placeholder_check=False, where="An address verified in Brevo > Senders"),
            _var(ctx, "BREVO_SENDER_NAME", display=lambda v: v),
        ]
    else:
        variables += [
            _var(ctx, "MAIL_SERVER", required=True, where="Your mail provider's SMTP host"),
            _var(ctx, "MAIL_PORT", display=lambda v: v),
            _var(ctx, "MAIL_USERNAME", required=True),
            _var(ctx, "MAIL_PASSWORD", required=True, secret=True),
            _var(ctx, "MAIL_DEFAULT_SENDER", required=True, placeholder_check=False),
        ]
    return _service("email", "E-mail", "Verification codes and password resets.", variables, can_test=True,
                    note="'Sent' in the app only means the provider accepted the message. Use the Test button and check the provider's log for delivery.",
                    extra=_outbox_stats())


def _outbox_stats():
    try:
        from sqlalchemy import func
        from app.extensions import db
        from app.models import EmailOutbox
        counts = dict(db.session.query(EmailOutbox.status, func.count(EmailOutbox.id)).group_by(EmailOutbox.status).all())
        last = EmailOutbox.query.filter(EmailOutbox.last_error.isnot(None)).order_by(EmailOutbox.id.desc()).first()
        return {"outbox": counts, "last_error": (last.last_error or "")[:300] if last else None}
    except Exception:
        return {}


def _fallback_vars(ctx, n):
    """Settings for fallback provider n. It is optional, but if any of key / model / address is given, all three are needed."""
    prefix = f"AI_FALLBACK_{n}_"
    given = [bool(ctx.get(prefix + part)) for part in ("API_KEY", "MODEL", "BASE_URL")]
    partial = any(given) and not all(given)

    def https(v):
        return (OK, "Looks right.") if v.startswith("https://") else (ERROR, "Must start with https://")

    rows = [
        _var(ctx, prefix + "NAME", display=lambda v: v, where="A label for this provider, e.g. Groq"),
        _var(ctx, prefix + "BASE_URL", required=partial, check=https, display=lambda v: v, where="The provider's OpenAI-compatible address"),
        _var(ctx, prefix + "API_KEY", required=partial, secret=True, where="From that provider's dashboard"),
        _var(ctx, prefix + "MODEL", required=partial, display=lambda v: v, where="The model's exact code name"),
        _var(ctx, prefix + "API_STYLE", display=lambda v: v, where="chat for almost every provider"),
    ]
    if partial:
        for row in rows:
            if row["status"] == ERROR and not row["set"]:
                row["message"] = f"Fallback {n} needs its API key, model and base URL together."
    return rows


def _ai(ctx):
    from urllib.parse import urlparse as _up
    from app.services import ai_service

    def style(v):
        base = ctx.get("AI_BASE_URL", "https://api.openai.com/v1")
        if v.lower() == "responses" and "api.openai.com" not in base:
            return WARN, "Most providers other than OpenAI itself need: chat"
        return OK, "Looks right."

    variables = [
        _var(ctx, "AI_API_KEY", secret=True, where="Your AI provider's dashboard (e.g. Google AI Studio)"),
        _var(ctx, "AI_BASE_URL", display=lambda v: v, where="e.g. https://generativelanguage.googleapis.com/v1beta/openai"),
        _var(ctx, "AI_MODEL", required=bool(ctx.get("AI_API_KEY")), display=lambda v: v, where="The model's code name"),
        _var(ctx, "AI_API_STYLE", check=style, display=lambda v: v, where="chat for Gemini, Groq, OpenRouter, Mistral..."),
        _var(ctx, "AI_EMBEDDING_MODEL", display=lambda v: v, where="Optional: finds notes by meaning (primary provider only)"),
        _var(ctx, "QUESTION_ENGINE", display=lambda v: v, where="ai (AI writes the questions) or rules"),
    ] + _fallback_vars(ctx, 1) + _fallback_vars(ctx, 2) + _fallback_vars(ctx, 3)
    try:
        chain = [{"slot": p["slot"], "name": p["name"], "model": p["model"], "host": _up(p["base_url"]).hostname or p["base_url"]}
                 for p in ai_service.providers()]
    except Exception:
        chain = []
    trigger = next((k for k in ("AI_API_KEY", "AI_FALLBACK_1_API_KEY", "AI_FALLBACK_2_API_KEY", "AI_FALLBACK_3_API_KEY") if ctx.get(k)), "AI_API_KEY")
    if len(chain) == 1:
        note = "No fallback provider is set: if this provider is rate-limited or down, AI features stop. Add a fallback below."
    elif len(chain) > 1:
        note = "Providers are tried in this order: " + " -> ".join(f"{c['name']} ({c['model']})" for c in chain) + "."
    else:
        note = "Without an AI key the older rule-based question generator is used."
    return _service("ai", "AI providers (primary + fallbacks)", "Writes questions, marks answers and powers the copilot.",
                    variables, optional=True, trigger=trigger, can_test=True, note=note, extra={"providers": chain})


def _daraja(ctx):
    def env(v):
        if v.lower() == "sandbox":
            return OK, "Sandbox: test payments only, no real money."
        return (OK, "Live: real money.") if v.lower() == "production" else (ERROR, "Must be sandbox or production.")

    def callback_url(v):
        if "example.com" in v:
            return ERROR, "Still the example address. Use https://<your site>/api/payments/callback"
        if not v.startswith("https://"):
            return ERROR, "Safaricom needs an https:// address."
        if "/api/payments/callback" not in v:
            return WARN, "Should end with /api/payments/callback"
        return OK, "Looks right."

    def callback_secret(v):
        return (OK, "Long enough.") if len(v) >= 24 else (ERROR, "Must be at least 24 characters.")

    started = bool(ctx.get("DARAJA_CONSUMER_KEY"))
    return _service("daraja", "M-Pesa (Daraja)", "Takes subscription payments by STK Push.", [
        _var(ctx, "DARAJA_ENV", check=env, display=lambda v: v),
        _var(ctx, "DARAJA_CONSUMER_KEY", secret=True, where="Daraja > My Apps"),
        _var(ctx, "DARAJA_CONSUMER_SECRET", required=started, secret=True, where="Daraja > My Apps"),
        _var(ctx, "DARAJA_SHORTCODE", required=started, display=lambda v: v, where="Sandbox test code: 174379"),
        _var(ctx, "DARAJA_PASSKEY", required=started, secret=True, where="Daraja test credentials for Lipa Na M-Pesa Express"),
        _var(ctx, "DARAJA_CALLBACK_SECRET", required=started, secret=True, check=callback_secret, where="Render: generated by render.yaml"),
        _var(ctx, "DARAJA_CALLBACK_URL", required=started, check=callback_url,
             display=lambda v: re.sub(r"(/api/payments/callback).*", r"\1", v)[:140], where="https://<your site>/api/payments/callback"),
        _var(ctx, "DARAJA_CALLBACK_ALLOWED_IPS", display=lambda v: v[:140],
             where="Optional: Safaricom source IPs. Empty = the secret in the URL is the only protection"),
    ], optional=True, trigger="DARAJA_CONSUMER_KEY", can_test=True)


def _background(ctx):
    eager = ctx.flag("CELERY_TASK_ALWAYS_EAGER")
    last = ctx.app.config.get("LAST_CRON_RUN")

    def cron_secret(v):
        return (OK, "Long enough.") if len(v) >= 24 else (ERROR, "Must be at least 24 characters or the scheduled-jobs address is disabled.")

    def broker(v):
        return OK, "Queue server configured."

    variables = [
        _var(ctx, "CELERY_TASK_ALWAYS_EAGER", display=lambda v: v, where="true = no worker; jobs run inside the web server"),
        _var(ctx, "CELERY_BROKER_URL", secret=True, check=broker, display=_scheme, where="Only needed once you run a worker (Redis address)"),
        _var(ctx, "PROCESS_UPLOADS_IN_BACKGROUND", display=lambda v: v, where="true on hosts with no worker"),
        _var(ctx, "CRON_SECRET", secret=True, check=cron_secret, missing=WARN, where="Render: generated by render.yaml. Used in the cron-job.org address"),
    ]
    cron = {"seen": bool(last)}
    if last:
        age = int((utcnow() - last["at"]).total_seconds() // 60)
        cron.update({"minutes_ago": age, "failed_jobs": last.get("failed_jobs", [])})
        if age > 15:
            variables.append({"name": "Scheduled jobs (cron)", "set": True, "secret": False, "required": False, "value": f"{age} minutes ago",
                              "status": WARN, "message": "No call for over 15 minutes. Check your cron-job.org job.", "where": ""})
        elif last.get("failed_jobs"):
            variables.append({"name": "Scheduled jobs (cron)", "set": True, "secret": False, "required": False, "value": f"{age} minutes ago",
                              "status": WARN, "message": "Some jobs failed: " + ", ".join(last["failed_jobs"]), "where": ""})
        else:
            variables.append({"name": "Scheduled jobs (cron)", "set": True, "secret": False, "required": False, "value": f"{age} minutes ago",
                              "status": OK, "message": "Running on schedule.", "where": ""})
    else:
        variables.append({"name": "Scheduled jobs (cron)", "set": False, "secret": False, "required": False, "value": None,
                          "status": WARN, "message": "No scheduled call seen since the server last started. Check cron-job.org (this resets on every deploy).", "where": ""})
    return _service("background", "Background jobs and schedules", "Emails, payment checks and reminders run on a schedule.",
                    variables, note="With no worker, an outside timer (cron-job.org) must call the cron address every 5 minutes." if eager else "")


def _monitoring(ctx):
    def dsn(v):
        return (OK, "Looks like a Sentry address.") if v.startswith("https://") and "@" in v else (ERROR, "Should look like https://<key>@<host>/<project>")

    return _service("monitoring", "Error tracking (Sentry)", "Emails you when the app crashes.", [
        _var(ctx, "SENTRY_DSN", secret=True, check=dsn, display=_host, where="Sentry > Project Settings > Client Keys (DSN)"),
        _var(ctx, "SENTRY_TRACES_SAMPLE_RATE", display=lambda v: v, where="0 to 0.05 saves the free quota"),
    ], optional=True, trigger="SENTRY_DSN", can_test=True)


def build_report(app):
    ctx = _Ctx(app)
    services = [_core(ctx), _database(ctx), _admin(ctx), _storage(ctx), _email(ctx), _ai(ctx), _daraja(ctx),
                _background(ctx), _monitoring(ctx)]
    summary = {OK: 0, WARN: 0, ERROR: 0, OFF: 0}
    for s in services:
        summary[s["status"]] += 1
    return {"generated_at": utcnow().isoformat() + "Z", "environment": ctx.get("FLASK_ENV", "production"),
            "summary": summary, "services": services}


# ---------------------------------------------------------------------------
# Live checks (talk to the real service)
# ---------------------------------------------------------------------------

def _result(status, message, **details):
    return {"status": status, "message": message, "details": details, "checked_at": utcnow().isoformat() + "Z"}


def _check_database(ctx, options):
    from sqlalchemy import text
    from app.extensions import db
    started = time.time()
    db.session.execute(text("SELECT 1"))
    dialect = db.engine.dialect.name
    return _result(OK, f"Connected to {dialect} in {int((time.time() - started) * 1000)} ms.", dialect=dialect)


def _check_storage(ctx, options):
    backend = (ctx.get("STORAGE_BACKEND", "local") or "local").lower()
    marker = f"healthcheck-{uuid.uuid4().hex}.txt"
    if backend == "s3":
        from app.services import media_service
        client = media_service._s3_client()
        bucket, key = ctx.get("S3_BUCKET"), f"healthcheck/{marker}"
        client.put_object(Bucket=bucket, Key=key, Body=b"studypulse")
        body = client.get_object(Bucket=bucket, Key=key)["Body"].read()
        client.delete_object(Bucket=bucket, Key=key)
        if body != b"studypulse":
            return _result(ERROR, "Wrote a test file but read back different content.")
        return _result(OK, f"Wrote, read and deleted a test file in bucket '{bucket}'.", backend="s3")
    if backend == "cloudinary":
        import cloudinary
        import cloudinary.api
        cloudinary.config(cloud_name=ctx.get("CLOUDINARY_CLOUD_NAME"), api_key=ctx.get("CLOUDINARY_API_KEY"),
                          api_secret=ctx.get("CLOUDINARY_API_SECRET"), secure=True)
        cloudinary.api.ping()
        return _result(OK, "Cloudinary accepted the credentials.", backend="cloudinary")
    folder = ctx.get("UPLOAD_FOLDER") or ctx.app.config.get("UPLOAD_FOLDER")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, marker)
    with open(path, "wb") as fh:
        fh.write(b"studypulse")
    with open(path, "rb") as fh:
        ok = fh.read() == b"studypulse"
    os.remove(path)
    status = OK if ok else ERROR
    msg = "The server's disk is writable."
    if ctx.production:
        status, msg = WARN, "The disk is writable, but local files are lost on redeploy. Use s3 or cloudinary for real use."
    return _result(status, msg, backend="local")


def _check_email(ctx, options):
    import requests
    provider = (ctx.get("EMAIL_PROVIDER", "smtp") or "smtp").lower()
    steps = []
    if provider == "brevo_api":
        key, sender = ctx.get("BREVO_API_KEY"), ctx.get("BREVO_SENDER_EMAIL")
        if not key:
            return _result(ERROR, "BREVO_API_KEY is not set.")
        headers = {"api-key": key, "accept": "application/json"}
        account = requests.get("https://api.brevo.com/v3/account", headers=headers, timeout=15)
        if account.status_code in (401, 403):
            return _result(ERROR, "Brevo rejected the API key. Create a new key in Brevo > SMTP & API.")
        account.raise_for_status()
        steps.append("Brevo accepted the API key.")
        listing = requests.get("https://api.brevo.com/v3/senders", headers=headers, timeout=15)
        status = OK
        if listing.ok:
            senders = (listing.json() or {}).get("senders") or []
            match = next((s for s in senders if str(s.get("email", "")).lower() == sender.lower()), None)
            if match is None:
                status = WARN
                steps.append(f"The sender {sender} is not in your Brevo sender list. Add and verify it "
                             f"(if you authenticated its whole domain instead, this can be ignored).")
            elif not match.get("active"):
                status = ERROR
                steps.append(f"The sender {sender} exists but is NOT verified yet. Click the confirmation link Brevo emailed to it.")
            else:
                steps.append(f"The sender {sender} is verified in Brevo.")
        else:
            status = WARN
            steps.append("Could not read Brevo's sender list, so the sender was not checked.")
    else:
        import smtplib
        host, port = ctx.get("MAIL_SERVER"), int(ctx.get("MAIL_PORT", "587") or 587)
        if not host:
            return _result(ERROR, "MAIL_SERVER is not set.")
        status = OK
        with smtplib.SMTP(host, port, timeout=10) as smtp:
            if ctx.get("MAIL_USE_TLS", "true").lower() != "false":
                smtp.starttls()
            if ctx.get("MAIL_USERNAME"):
                smtp.login(ctx.get("MAIL_USERNAME"), ctx.get("MAIL_PASSWORD"))
        steps.append(f"Connected to {host}:{port} and logged in.")
    target = options.get("send_test_to")
    if target and status != ERROR:
        from app.services import mail_service
        sent = mail_service.send_email(target, "StudyPulse e-mail test",
                                       "<p>This is a test message from your StudyPulse Configuration screen.</p>",
                                       "This is a test message from your StudyPulse Configuration screen.")
        steps.append(f"Test e-mail {'handed to the provider' if sent else 'was REFUSED by the provider'} for {target}. "
                     f"Check that inbox (and spam), and your provider's log, to confirm delivery.")
        if not sent:
            status = ERROR
    return _result(status, " ".join(steps))


def _model_suggestions(ctx, provider):
    """When a provider says 'not found', ask it which models its key can use and suggest the closest names.
    Best effort: any problem here just means no suggestion."""
    import difflib
    import requests
    try:
        resp = requests.get(f"{provider['base_url']}/models", headers={"Authorization": f"Bearer {provider['api_key']}"}, timeout=15)
        resp.raise_for_status()
        ids = [str(m.get("id", "")).replace("models/", "") for m in (resp.json() or {}).get("data", []) if isinstance(m, dict)]
    except Exception:
        return ""
    ids = [i for i in ids if i]
    if not ids:
        return ""
    close = difflib.get_close_matches(provider["model"].replace("models/", ""), ids, n=3, cutoff=0.4)
    text = f" Models this key can use include: {', '.join(ids[:12])}."
    if close:
        text += f" Did you mean: {', '.join(close)}?"
    return text


def _test_provider(ctx, provider):
    import requests
    from app.services import ai_service
    started = time.time()
    try:
        reply = ai_service._call("Reply with the single word OK.", "ping", max_output_tokens=16, timeout=25, provider=provider)
    except requests.HTTPError as exc:
        code = getattr(exc.response, "status_code", 0)
        hint = {401: "The API key was rejected.", 403: "The API key is not allowed to use this model.",
                404: "The model name or base URL is wrong.", 429: "Rate limit or free quota used up; wait and try again.",
                400: "The provider refused the request: check the API style (chat vs responses) and the model name."}.get(code, "The provider returned an error.")
        suggestion = _model_suggestions(ctx, provider) if code in (400, 404) else ""
        return False, f"{hint} (HTTP {code}){suggestion}", None
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}", None
    ms = int((time.time() - started) * 1000)
    return True, f"The AI answered in {ms} ms.", ms


def _check_ai(ctx, options):
    from app.services import ai_service
    plist = ai_service.providers()
    if not plist:
        return _result(OFF, "No AI provider is fully configured (it needs an API key and a model), so the AI is off.")
    outcomes = [(p, *_test_provider(ctx, p)) for p in plist]
    passed = [o for o in outcomes if o[1]]
    summary = [{"name": p["name"], "model": p["model"], "ok": ok, "ms": ms} for p, ok, _text, ms in outcomes]
    if len(outcomes) == 1:
        p, ok, text, ms = outcomes[0]
        return _result(OK if ok else ERROR, _redact(ctx, text), model=p["model"], providers=summary)
    lines = [f"{p['name']} ({p['model']}): {text}" for p, ok, text, _ms in outcomes]
    if len(passed) == len(outcomes):
        status, head = OK, "All providers answered."
    elif passed:
        status, head = WARN, (f"{len(outcomes) - len(passed)} of {len(outcomes)} providers failed, but AI features keep working "
                              f"on {passed[0][0]['name']}. Fix the failing one(s) so you keep a backup.")
    else:
        status, head = ERROR, "No provider answered."
    return _result(status, _redact(ctx, head + "\n" + "\n".join(lines)), providers=summary)


def _check_daraja(ctx, options):
    from app.services import daraja_service
    if not ctx.get("DARAJA_CONSUMER_KEY"):
        return _result(OFF, "M-Pesa is not configured.")
    token = daraja_service.get_access_token()
    env = ctx.get("DARAJA_ENV", "sandbox")
    return _result(OK, f"Safaricom accepted the key and secret ({env}). This does not test the callback address or passkey; "
                       f"make a test payment for that.", environment=env, token_received=bool(token))


def _check_monitoring(ctx, options):
    if not ctx.get("SENTRY_DSN"):
        return _result(OFF, "SENTRY_DSN is not set.")
    import sentry_sdk
    try:
        active = sentry_sdk.get_client().is_active()
    except AttributeError:                                    # older sentry-sdk
        active = sentry_sdk.Hub.current.client is not None
    if not active:
        return _result(WARN, "SENTRY_DSN is set but Sentry did not start. Redeploy after setting it and check the log.")
    event_id = sentry_sdk.capture_message("StudyPulse configuration test (sent by the Super Administrator)")
    return _result(OK, "A test event was sent. It should appear in Sentry within a minute.", event_id=str(event_id))


_CHECKS = {"database": _check_database, "storage": _check_storage, "email": _check_email, "ai": _check_ai,
           "daraja": _check_daraja, "monitoring": _check_monitoring}
CHECKABLE = tuple(_CHECKS)


def run_check(app, service_id, options=None):
    ctx = _Ctx(app)
    fn = _CHECKS.get(service_id)
    if fn is None:
        raise KeyError(service_id)
    try:
        return fn(ctx, options or {})
    except Exception as exc:                                              # a failing test is a result, not a crash
        return _result(ERROR, f"{type(exc).__name__}: {_redact(ctx, exc)}")

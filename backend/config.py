"""
Configuration for the StudyPulse backend.

All secrets are read from environment variables so that the same code can be
run locally, in Docker, or on a cloud host without modification. Sensible
defaults are provided ONLY for local development / evaluation; a real
deployment should always set these via environment variables or a .env file
that is never committed to version control.
"""
import os
from datetime import timedelta

basedir = os.path.abspath(os.path.dirname(__file__))


def public_site_url():
    """The address people open the site at.

    FRONTEND_URL wins when set. On Render the platform tells every web service its own public
    address (RENDER_EXTERNAL_URL) while it runs, so a first deploy needs no manual address;
    otherwise the local development address is used.
    """
    return (os.environ.get("FRONTEND_URL") or os.environ.get("RENDER_EXTERNAL_URL") or "http://localhost:5173").strip().rstrip("/")


def normalise_db_url(url):
    """Hosts hand out `postgres://...` or `postgresql://...`; SQLAlchemy 2 rejects the first
    and needs the driver named for the second to be explicit."""
    for old in ("postgres://", "postgresql://"):
        if url.startswith(old):
            return "postgresql+psycopg2://" + url[len(old):]
    return url


class Config:
    # --- Core Flask ---
    SECRET_KEY = os.environ.get("SECRET_KEY", "")
    JWT_SECRET_KEY = os.environ.get("JWT_SECRET_KEY", "")
    JWT_ACCESS_TOKEN_EXPIRES = timedelta(hours=8)
    JWT_RESET_TOKEN_EXPIRES = timedelta(minutes=30)

    # --- Database ---
    DB_USER = os.environ.get("POSTGRES_USER", "study_planner")
    DB_PASSWORD = os.environ.get("POSTGRES_PASSWORD", "<STRONG_DB_PASSWORD>")
    DB_HOST = os.environ.get("POSTGRES_HOST", "localhost")
    DB_PORT = os.environ.get("POSTGRES_PORT", "5432")
    DB_NAME = os.environ.get("POSTGRES_DB", "study_planner_db")

    SQLALCHEMY_DATABASE_URI = normalise_db_url(
        os.environ.get("DATABASE_URL") or f"postgresql+psycopg2://{DB_USER}:{DB_PASSWORD}@{DB_HOST}:{DB_PORT}/{DB_NAME}"
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}

    # --- File uploads ---
    UPLOAD_FOLDER = os.environ.get("UPLOAD_FOLDER", os.path.join(basedir, "uploads"))
    MAX_CONTENT_LENGTH = 20 * 1024 * 1024  # 20MB per academic document
    OCR_ENABLED = os.environ.get("OCR_ENABLED", "true").lower() in {"1", "true", "yes", "on"}
    OCR_MAX_PAGES = int(os.environ.get("OCR_MAX_PAGES", "25"))
    OCR_LANGUAGE = os.environ.get("OCR_LANGUAGE", "eng")
    OCR_MIN_TEXT_CHARS = int(os.environ.get("OCR_MIN_TEXT_CHARS", "40"))
    ALLOWED_EXTENSIONS = {
        "pdf", "doc", "docx", "ppt", "pptx", "txt",
        "md", "markdown", "rtf", "csv",
        "xls", "xlsx", "ods", "odt",
        "html", "htm", "epub",
        "jpg", "jpeg", "png",
    }

    # --- Security ---
    MAX_LOGIN_ATTEMPTS = 5
    LOGIN_LOCKOUT_MINUTES = 5
    BCRYPT_ROUNDS = 12

    # --- Business rules (also configurable at runtime by Administrators) ---
    DEFAULT_MASTERY_THRESHOLD = 70.0
    MAX_UNITS_PER_SEMESTER = 15
    MAX_QUIZ_QUESTIONS = 10
    MAX_QUIZ_QUESTIONS_CAP = 50

    # --- Super Administrator bootstrap (see app/services/superadmin_guard.py) ---
    # NOTE: these are the credentials for the ONE invincible, protected
    # account in the system. They can be overridden via environment
    # variables at deploy time; the values below are the project's chosen
    # defaults for this build.
    SUPERADMIN_EMAIL = os.environ.get("SUPERADMIN_EMAIL", "")
    SUPERADMIN_PASSWORD = os.environ.get("SUPERADMIN_PASSWORD", "")
    SUPERADMIN_NAME = os.environ.get("SUPERADMIN_NAME", "System Super Administrator")
    # One-time correction switch. init_db.py normally never touches an existing Super Administrator.
    # If the account was seeded with a typo in the email, set SUPERADMIN_SYNC_EMAIL=true together with the
    # correct SUPERADMIN_EMAIL, redeploy once, then REMOVE this variable again.
    SUPERADMIN_SYNC_EMAIL = os.environ.get("SUPERADMIN_SYNC_EMAIL", "").strip().lower() in {"1", "true", "yes"}

    # --- CORS ---
    CORS_ORIGINS = [o.strip() for o in (os.environ.get("CORS_ORIGINS") or public_site_url()).split(",") if o.strip()]

    # --- Geo-restriction / VPN blocking ---
    # See app/services/geo_restriction.py for full behaviour. Modes:
    #   "off"        - disabled entirely (default, so the app runs
    #                  out-of-the-box without needing any external service).
    #   "cloudflare" - trusts the CF-IPCountry header set automatically by
    #                  Cloudflare. This is the recommended production setup:
    #                  put the site behind Cloudflare and let its own
    #                  country/VPN firewall rules do the heavy lifting; this
    #                  mode is then just a defence-in-depth backstop.
    #   "api"        - looks up each new IP's country via a free geo-IP API
    #                  (ip-api.com by default) with an in-memory cache, for
    #                  deployments that are NOT behind Cloudflare. The free
    #                  tier is rate-limited (~45 requests/minute) and is not
    #                  a substitute for a paid service at real scale.
    GEO_RESTRICTION_MODE = os.environ.get("GEO_RESTRICTION_MODE", "off")
    # Only true when the origin is reachable exclusively through Cloudflare; otherwise
    # any client could forge the CF-IPCountry header.
    GEO_TRUST_CF_HEADER = os.environ.get("GEO_TRUST_CF_HEADER", "false").lower() == "true"
    GEO_ALLOWED_COUNTRY = os.environ.get("GEO_ALLOWED_COUNTRY", "KE")
    # Comma-separated IPs that always bypass the country/VPN check (e.g. the
    # developer's own home/office IP, or a support team's static IP).
    GEO_BYPASS_IPS = [ip.strip() for ip in os.environ.get("GEO_BYPASS_IPS", "127.0.0.1,::1").split(",") if ip.strip()]
    # If the geo-lookup itself fails (API down/timeout), "open" lets the
    # request through (favours availability) and "closed" blocks it
    # (favours strict enforcement). Availability-first is the safer default
    # for a student-facing tool where an outage of a third-party geo API
    # should not take down the whole system.
    GEO_FAIL_MODE = os.environ.get("GEO_FAIL_MODE", "open")
    GEO_API_URL = os.environ.get("GEO_API_URL") or "http://ip-api.com/json/{ip}?fields=status,countryCode"
    GEO_CACHE_TTL_SECONDS = int(os.environ.get("GEO_CACHE_TTL_SECONDS", 21600))  # 6 hours

    # VPN/proxy detection is disabled by default because reliable detection
    # requires a paid IP-reputation provider - there is no good free
    # equivalent. Setting VPN_CHECK_API_KEY (an IPQualityScore key by
    # default) turns this on. See app/services/geo_restriction.py.
    VPN_CHECK_ENABLED = os.environ.get("VPN_CHECK_ENABLED", "false").lower() == "true"
    VPN_CHECK_API_KEY = os.environ.get("VPN_CHECK_API_KEY", "")
    VPN_CHECK_API_URL = os.environ.get("VPN_CHECK_API_URL") or "https://ipqualityscore.com/api/json/ip/{key}/{ip}?strictness=1"

    # --- Background task queue (Celery + Redis) ---
    # If CELERY_BROKER_URL is unset, tasks run "eagerly" - synchronously,
    # in-process, no Redis or separate worker needed - which is what keeps
    # PDF upload processing working with zero extra setup. Set
    # CELERY_BROKER_URL (and start a worker process - see celery_worker.py)
    # to move that work onto a background queue for real concurrent scale.
    CELERY_BROKER_URL = os.environ.get("CELERY_BROKER_URL", "")
    CELERY_RESULT_BACKEND = os.environ.get("CELERY_RESULT_BACKEND", CELERY_BROKER_URL)
    CELERY_TASK_ALWAYS_EAGER = os.environ.get("CELERY_TASK_ALWAYS_EAGER", "" if CELERY_BROKER_URL else "true").lower() == "true"

    # --- Object / media storage ---
    # STORAGE_BACKEND: "local" (default, zero-config) | "cloudinary" | "s3"
    # (any S3-compatible endpoint - AWS S3, DigitalOcean Spaces, Backblaze
    # B2, etc). See app/services/media_service.py. Applies to both PDF
    # uploads and avatar uploads.
    STORAGE_BACKEND = os.environ.get("STORAGE_BACKEND", "local")
    CLOUDINARY_CLOUD_NAME = os.environ.get("CLOUDINARY_CLOUD_NAME", "")
    CLOUDINARY_API_KEY = os.environ.get("CLOUDINARY_API_KEY", "")
    CLOUDINARY_API_SECRET = os.environ.get("CLOUDINARY_API_SECRET", "")
    S3_BUCKET = os.environ.get("S3_BUCKET", "")
    S3_REGION = os.environ.get("S3_REGION", "us-east-1")
    S3_ACCESS_KEY_ID = os.environ.get("S3_ACCESS_KEY_ID", "")
    S3_SECRET_ACCESS_KEY = os.environ.get("S3_SECRET_ACCESS_KEY", "")
    S3_ENDPOINT_URL = os.environ.get("S3_ENDPOINT_URL", "")  # set for non-AWS S3-compatible providers

    # --- Disaster recovery / document processing backups ---
    BACKUP_FOLDER = os.environ.get("BACKUP_FOLDER", os.path.join(basedir, "backups"))
    BACKUP_S3_BUCKET = os.environ.get("BACKUP_S3_BUCKET", "")
    BACKUP_S3_PREFIX = os.environ.get("BACKUP_S3_PREFIX", "studypulse-backups")
    BACKUP_S3_SSE = os.environ.get("BACKUP_S3_SSE", "AES256")
    BACKUP_USE_PRIMARY_S3 = os.environ.get("BACKUP_USE_PRIMARY_S3", "false").lower() == "true"
    DB_BACKUP_FOLDER = os.environ.get("DB_BACKUP_FOLDER", os.path.join(basedir, "backups", "database"))
    DB_BACKUP_RETENTION_DAYS = int(os.environ.get("DB_BACKUP_RETENTION_DAYS", "30"))

    # --- Error tracking (Sentry) ---
    SENTRY_DSN = os.environ.get("SENTRY_DSN", "")

    # --- M-Pesa (Safaricom Daraja) payments ---
    # DARAJA_ENV: "sandbox" (default, for testing against Safaricom's test
    # environment) or "production" (requires a real Paybill/Till number
    # from Safaricom's Go-Live process - see the accompanying report).
    DARAJA_ENV = os.environ.get("DARAJA_ENV", "sandbox")
    DARAJA_CONSUMER_KEY = os.environ.get("DARAJA_CONSUMER_KEY", "")
    DARAJA_CONSUMER_SECRET = os.environ.get("DARAJA_CONSUMER_SECRET", "")
    DARAJA_SHORTCODE = os.environ.get("DARAJA_SHORTCODE", "174379")  # 174379 is Safaricom's shared sandbox test shortcode
    DARAJA_PASSKEY = os.environ.get("DARAJA_PASSKEY", "")
    DARAJA_CALLBACK_SECRET = os.environ.get("DARAJA_CALLBACK_SECRET", "")
    # Comma-separated Safaricom callback source IPs. Empty = no IP check (secret only).
    # Reject passwords found in known breaches (HIBP k-anonymity range API; fails open).
    PASSWORD_BREACH_CHECK = os.environ.get("PASSWORD_BREACH_CHECK", "true").lower() == "true"
    # true = before a payment is activated from Safaricom's callback, ask Safaricom's own status API to confirm it.
    # A leaked callback secret then cannot be used to forge a payment. If Safaricom does not answer in time the
    # payment simply stays pending and the 5-minute reconciliation job finishes it.
    # Untrusted uploads are opened only in a locked-down child process (see app/services/sandbox.py). Keep this on.
    SANDBOX_UPLOADS = os.environ.get("SANDBOX_UPLOADS", "true").lower() == "true"
    SANDBOX_MEMORY_MB = int(os.environ.get("SANDBOX_MEMORY_MB", "2048"))
    SANDBOX_TIMEOUT_SECONDS = int(os.environ.get("SANDBOX_TIMEOUT_SECONDS", "120"))
    # Spending guard for the AI provider (Gemini/OpenAI bill per request). 0 = no limit.
    # When a limit is reached, AI features quietly fall back to their non-AI behaviour until the next day.
    AI_DAILY_CALL_LIMIT = int(os.environ.get("AI_DAILY_CALL_LIMIT", "3000"))            # all students together
    AI_DAILY_CALLS_PER_USER = int(os.environ.get("AI_DAILY_CALLS_PER_USER", "300"))     # one student, for chat-style features
    DARAJA_CONFIRM_CALLBACKS = os.environ.get("DARAJA_CONFIRM_CALLBACKS", "true").lower() == "true"
    DARAJA_CALLBACK_ALLOWED_IPS = os.environ.get("DARAJA_CALLBACK_ALLOWED_IPS", "")
    # Must be a real, publicly-reachable HTTPS URL in production - Safaricom
    # will not call back to localhost. Use ngrok (or similar) for local
    # testing against the sandbox.
    DARAJA_CALLBACK_URL = os.environ.get("DARAJA_CALLBACK_URL", "https://example.com/api/payments/callback")

    # --- Avatar uploads ---
    AVATAR_FOLDER = os.environ.get("AVATAR_FOLDER", os.path.join(basedir, "uploads", "avatars"))
    ISSUE_FOLDER = os.environ.get("ISSUE_FOLDER", os.path.join(basedir, "uploads", "issues"))
    AVATAR_MAX_CONTENT_LENGTH = 5 * 1024 * 1024  # 5MB
    AVATAR_ALLOWED_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}
    AVATAR_SIZE_PX = 512  # square output size, matching a WhatsApp-style avatar

    # --- Rate limiting (Flask-Limiter) ---
    # Protects login, registration, and password-reset endpoints against
    # brute-force / credential-stuffing bots, independently of the
    # per-account 5-attempt lockout in FR-AUTH-08 (that protects one
    # account; this protects the server from high-volume automated abuse
    # across many accounts/IPs).
    RATELIMIT_STORAGE_URI = os.environ.get("RATELIMIT_STORAGE_URI", "memory://")

    # Browser authentication hardening. Access JWTs are HttpOnly cookies; the
    # CSRF token is a separate non-HttpOnly cookie echoed in X-CSRF-Token.
    SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", "false").lower() == "true"
    SESSION_COOKIE_SAMESITE = os.environ.get("SESSION_COOKIE_SAMESITE", "Lax")
    TRUSTED_HOSTS = [h.strip() for h in os.environ.get("TRUSTED_HOSTS", "").split(",") if h.strip()]
    TRUST_PROXY_HOPS = int(os.environ.get("TRUST_PROXY_HOPS", "0"))

    # Optional LLM gateway (see app/services/ai_service.py). Read here, like
    # every other integration, so it is visible to validate_production_config().
    AI_API_KEY = os.environ.get("AI_API_KEY", "")
    AI_ENABLED = os.environ.get("AI_ENABLED", "true")
    AI_BASE_URL = os.environ.get("AI_BASE_URL", "")
    # "responses" (OpenAI's newer format) or "chat" (/chat/completions, what most other providers offer).
    # Set true ONLY when exactly one app process runs (e.g. a free single web service): then the
    # in-memory rate limiter is correct. With several processes it would not be shared.
    # Long random secret for /api/internal/cron/<secret>. Empty = that endpoint is switched off.
    # Serve the built React app from this process (single-service hosting, e.g. Render free).
    SERVE_FRONTEND = os.environ.get("SERVE_FRONTEND", "false").lower() == "true"
    FRONTEND_DIST = os.environ.get("FRONTEND_DIST", "")
    CRON_SECRET = os.environ.get("CRON_SECRET", "")
    # DEMO ONLY: lets a production-mode app keep uploads on the server's own disk. On hosts such as
    # Render that disk is wiped on every restart, so students' files would silently disappear.
    ALLOW_LOCAL_STORAGE = os.environ.get("ALLOW_LOCAL_STORAGE", "false").lower() == "true"
    ALLOW_MEMORY_RATELIMIT = os.environ.get("ALLOW_MEMORY_RATELIMIT", "false").lower() == "true"
    AI_API_STYLE = os.environ.get("AI_API_STYLE", "responses")
    AI_CHAT_TOKEN_PARAM = os.environ.get("AI_CHAT_TOKEN_PARAM", "max_tokens")
    AI_MODEL = os.environ.get("AI_MODEL", "")
    # Optional: an embeddings model name offered by the same provider enables meaning-based
    # search in the copilot. Empty = word matching only.
    AI_EMBEDDING_MODEL = os.environ.get("AI_EMBEDDING_MODEL", "")
    SEMANTIC_MIN_SIMILARITY = float(os.environ.get("SEMANTIC_MIN_SIMILARITY", "0.35"))
    AI_JUDGE_MAX_PER_SUBMISSION = int(os.environ.get("AI_JUDGE_MAX_PER_SUBMISSION", "8"))

    # --- Fallback AI providers (optional). If the primary provider (AI_*) is rate-limited, down or misconfigured,
    # the app tries fallback 1, then fallback 2. Each needs its own key, model AND base URL. Any provider that
    # speaks the OpenAI-style /chat/completions format works. Embeddings always use the primary provider only.
    AI_FALLBACK_1_NAME = os.environ.get("AI_FALLBACK_1_NAME", "")
    AI_FALLBACK_1_BASE_URL = os.environ.get("AI_FALLBACK_1_BASE_URL", "")
    AI_FALLBACK_1_API_KEY = os.environ.get("AI_FALLBACK_1_API_KEY", "")
    AI_FALLBACK_1_MODEL = os.environ.get("AI_FALLBACK_1_MODEL", "")
    AI_FALLBACK_1_API_STYLE = os.environ.get("AI_FALLBACK_1_API_STYLE", "chat")
    AI_FALLBACK_2_NAME = os.environ.get("AI_FALLBACK_2_NAME", "")
    AI_FALLBACK_2_BASE_URL = os.environ.get("AI_FALLBACK_2_BASE_URL", "")
    AI_FALLBACK_2_API_KEY = os.environ.get("AI_FALLBACK_2_API_KEY", "")
    AI_FALLBACK_2_MODEL = os.environ.get("AI_FALLBACK_2_MODEL", "")
    AI_FALLBACK_2_API_STYLE = os.environ.get("AI_FALLBACK_2_API_STYLE", "chat")
    AI_FALLBACK_3_NAME = os.environ.get("AI_FALLBACK_3_NAME", "")
    AI_FALLBACK_3_BASE_URL = os.environ.get("AI_FALLBACK_3_BASE_URL", "")
    AI_FALLBACK_3_API_KEY = os.environ.get("AI_FALLBACK_3_API_KEY", "")
    AI_FALLBACK_3_MODEL = os.environ.get("AI_FALLBACK_3_MODEL", "")
    AI_FALLBACK_3_API_STYLE = os.environ.get("AI_FALLBACK_3_API_STYLE", "chat")

    # --- Question generation (AI writes the questions; every one is checked against the notes) ---
    # "ai"    = the AI provider writes the questions (needs AI_API_KEY + AI_MODEL; without them the older
    #           rule-based generator is used so the app still works offline and in tests).
    # "rules" = always use the older rule-based generator.
    QUESTION_ENGINE = os.environ.get("QUESTION_ENGINE", "ai").strip().lower()
    # When the AI is configured but a call fails (quota, outage), the default is to retry later rather than
    # fill the quiz with lower-quality rule-based questions. Set to true to accept the rule-based fallback.
    QUESTION_FALLBACK_TO_RULES = os.environ.get("QUESTION_FALLBACK_TO_RULES", "false").lower() == "true"
    AI_QUESTION_MAX_PER_UPLOAD = int(os.environ.get("AI_QUESTION_MAX_PER_UPLOAD", "60"))
    AI_QUESTION_MAX_CALLS = int(os.environ.get("AI_QUESTION_MAX_CALLS", "12"))
    AI_QUESTION_CHUNK_CHARS = int(os.environ.get("AI_QUESTION_CHUNK_CHARS", "5000"))
    # A second AI pass that re-reads each question against the notes and rejects the doubtful ones.
    AI_QUESTION_VERIFY = os.environ.get("AI_QUESTION_VERIFY", "true").lower() == "true"
    # Extra questions from the AI's own general knowledge, clearly labelled "beyond your notes". 0 = off.
    AI_EXTRA_QUESTIONS = int(os.environ.get("AI_EXTRA_QUESTIONS", "8"))
    # Real-life examples and extra facts shown in the study-session summary (AI general knowledge, labelled).
    AI_ENRICH_SESSION_SUMMARY = os.environ.get("AI_ENRICH_SESSION_SUMMARY", "true").lower() == "true"
    # Process uploads in a background thread and answer the upload request at once, so the browser never
    # waits (and never times out) while a large file is processed. Needed on hosts with no worker process.
    PROCESS_UPLOADS_IN_BACKGROUND = os.environ.get("PROCESS_UPLOADS_IN_BACKGROUND", "false").lower() == "true"
    # NOTE: the actual, enforced whole-request body size cap is Flask's own
    # MAX_CONTENT_LENGTH above (20MB). A separate SECURITY_MAX_REQUEST_BYTES
    # setting used to exist here but was never read anywhere in the app -
    # it looked like an active second guard but did nothing, which is worse
    # than not having it. Removed; if a distinct, larger reverse-proxy-level
    # cap is ever needed, set it in the proxy config (nginx `client_max_body_size`
    # / equivalent) where it's actually enforced.
    RATELIMIT_LOGIN = os.environ.get("RATELIMIT_LOGIN", "10 per minute;100 per hour")
    RATELIMIT_REGISTER = os.environ.get("RATELIMIT_REGISTER", "5 per minute;30 per hour")
    RATELIMIT_RESET = os.environ.get("RATELIMIT_RESET", "5 per minute;20 per hour")
    RATELIMIT_DEFAULT = os.environ.get("RATELIMIT_DEFAULT", "200 per minute")

    # --- Outbound email / verification ---
    EMAIL_PROVIDER = os.environ.get("EMAIL_PROVIDER", "smtp").lower()
    EMAIL_REQUIRED_IN_PRODUCTION = os.environ.get("EMAIL_REQUIRED_IN_PRODUCTION", "true").lower() == "true"
    EMAIL_OTP_TTL_MINUTES = int(os.environ.get("EMAIL_OTP_TTL_MINUTES", "10"))
    EMAIL_OTP_RESEND_COOLDOWN_SECONDS = int(os.environ.get("EMAIL_OTP_RESEND_COOLDOWN_SECONDS", "60"))
    EMAIL_OTP_MAX_ATTEMPTS = int(os.environ.get("EMAIL_OTP_MAX_ATTEMPTS", "5"))
    EMAIL_MAX_ATTEMPTS = int(os.environ.get("EMAIL_MAX_ATTEMPTS", "6"))
    BREVO_API_KEY = os.environ.get("BREVO_API_KEY", "")
    BREVO_SENDER_EMAIL = os.environ.get("BREVO_SENDER_EMAIL", "no-reply@studypulse.app")
    BREVO_SENDER_NAME = os.environ.get("BREVO_SENDER_NAME", "StudyPulse")
    MAIL_SERVER = os.environ.get("MAIL_SERVER", "smtp.gmail.com")
    MAIL_PORT = int(os.environ.get("MAIL_PORT", "587"))
    MAIL_USE_TLS = os.environ.get("MAIL_USE_TLS", "true").lower() == "true"
    MAIL_USERNAME = os.environ.get("MAIL_USERNAME", "")
    MAIL_PASSWORD = os.environ.get("MAIL_PASSWORD", "")
    MAIL_DEFAULT_SENDER = os.environ.get("MAIL_DEFAULT_SENDER", "StudyPulse <no-reply@studypulse.app>")

    FRONTEND_URL = public_site_url()


class DevelopmentConfig(Config):
    DEBUG = True


class ProductionConfig(Config):
    DEBUG = False


class TestingConfig(Config):
    TESTING = True
    PASSWORD_BREACH_CHECK = False   # tests never touch the network
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    # Fixed, obviously-fake secrets so `pytest` is genuinely self-contained
    # (no env vars required) as tests/conftest.py's own docstring promises,
    # and so CI's `testing`-only env (see .github/workflows/ci.yml) doesn't
    # need secrets injected. These values are only ever used for
    # TestingConfig; validate_production_config() (app/__init__.py) still
    # refuses to boot ProductionConfig without real secrets from the
    # environment, so this does not weaken production in any way.
    SECRET_KEY = os.environ.get("SECRET_KEY") or "test-secret-key-not-for-production-use"
    JWT_SECRET_KEY = os.environ.get("JWT_SECRET_KEY") or "test-jwt-secret-key-not-for-production-use"


config_by_name = {
    "development": DevelopmentConfig,
    "production": ProductionConfig,
    "testing": TestingConfig,
}

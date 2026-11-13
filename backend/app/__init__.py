import importlib
import os
import logging
from flask import Flask, jsonify, request, g, has_app_context
from config import config_by_name
from app.extensions import db, migrate, cors, limiter, celery


def create_app(config_name=None):
    config_name = config_name or os.environ.get("FLASK_ENV", "development")
    app = Flask(__name__)
    app.config.from_object(config_by_name.get(config_name, config_by_name["development"]))

    # Every <int:...> URL parameter is a database primary key (PostgreSQL INTEGER).
    # A larger number can never match a row, but would raise a database error (HTTP
    # 500) instead of the correct 404, so such URLs simply do not match any route.
    from werkzeug.routing import IntegerConverter

    class BoundedIntegerConverter(IntegerConverter):
        def __init__(self, map, fixed_digits=0, min=None, max=2_147_483_647, signed=False):
            super().__init__(map, fixed_digits=fixed_digits, min=min, max=max, signed=signed)

    app.url_map.converters["int"] = BoundedIntegerConverter

    from app.services import file_cleanup
    if not getattr(file_cleanup, "_registered", False):     # listeners are process-wide, register once
        file_cleanup.register()
        file_cleanup._registered = True

    # Apply proxy information only when the deployment explicitly declares
    # trusted proxy hops. Never blindly trust client-supplied X-Forwarded-*
    # headers.
    proxy_hops = int(app.config.get("TRUST_PROXY_HOPS", 0))
    if proxy_hops > 0:
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=proxy_hops, x_proto=proxy_hops, x_host=proxy_hops)

    if app.config.get("TRUSTED_HOSTS"):
        app.config["TRUSTED_HOSTS"] = list(app.config["TRUSTED_HOSTS"])

    from app.services.security import validate_production_config
    validate_production_config(app)

    configure_logging(app)
    configure_sentry(app)

    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
    os.makedirs(app.config["AVATAR_FOLDER"], exist_ok=True)
    os.makedirs(app.config.get("ISSUE_FOLDER", os.path.join(app.config["UPLOAD_FOLDER"], "issues")), exist_ok=True)

    db.init_app(app)
    migrate.init_app(app, db)
    cors.init_app(app, resources={r"/api/*": {"origins": app.config["CORS_ORIGINS"]}}, supports_credentials=True)

    limiter.init_app(app)
    configure_celery(app)

    if app.config.get("GEO_RESTRICTION_MODE", "off") != "off":
        from app.services.geo_restriction import enforce_geo_restriction
        app.before_request(enforce_geo_restriction)

    # IP ban list and maintenance-mode checks run on every request, ahead
    # of routing, so a banned IP or a maintenance window blocks access
    # before any business logic (or database query) runs.
    from app.services.access_control import enforce_ip_ban, enforce_maintenance_mode
    app.before_request(enforce_ip_ban)
    app.before_request(enforce_maintenance_mode)

    @app.after_request
    def apply_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        response.headers.setdefault("Cross-Origin-Resource-Policy", "same-site")
        if not app.config.get("DEBUG"):
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        if request.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    # Lightweight "who's active and what are they doing" tracking for the
    # Super Administrator Monitor page - throttled internally so it isn't
    # a database write on every single request (see the module for detail).
    from app.services.activity_tracker import track_activity, track_response_metrics
    app.before_request(track_activity)

    @app.before_request
    def _require_json_object():
        """Handlers do `request.get_json(silent=True) or {}` then `.get(...)`, so a
        JSON array/number/string body would raise AttributeError (HTTP 500)."""
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.mimetype == "application/json":
            body = request.get_json(silent=True)
            if body is not None and not isinstance(body, dict):
                return jsonify({"error": "Request body must be a JSON object."}), 400
        return None
    app.after_request(track_response_metrics)

    register_blueprints(app)
    register_error_handlers(app)
    from app.static_frontend import register_frontend
    register_frontend(app)

    @app.get("/api/health")
    def health():
        return jsonify({"status": "ok", "service": "StudyPulse API"}), 200

    return app


def configure_logging(app):
    """Structured-enough logging for a small deployment: timestamps, level,
    and logger name on every line, sent to stdout so any hosting platform's
    log collector (Docker logs, a PaaS's built-in log viewer, or a
    forwarder to a hosted logging service) can pick it up without extra
    configuration. For real production scale, point a log shipper (e.g.
    Filebeat/Vector) at stdout and forward to a searchable store (hosted
    ELK/Loki, or a SaaS like Better Stack) - this just makes sure the logs
    themselves are consistently formatted and structured enough to be
    useful once shipped somewhere."""
    level = logging.DEBUG if app.config.get("DEBUG") else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-8s [%(name)s] %(message)s",
    )
    app.logger.setLevel(level)


def configure_sentry(app):
    dsn = app.config.get("SENTRY_DSN")
    if not dsn:
        app.logger.info("[startup] SENTRY_DSN not set - error tracking disabled (this is fine for local/demo use).")
        return
    try:
        import sentry_sdk
        from sentry_sdk.integrations.flask import FlaskIntegration
        sentry_sdk.init(
            dsn=dsn,
            integrations=[FlaskIntegration()],
            traces_sample_rate=float(os.environ.get("SENTRY_TRACES_SAMPLE_RATE", 0.1)),
            environment=app.config.get("FLASK_ENV", "production"),
        )
        app.logger.info("[startup] Sentry error tracking enabled.")
    except Exception as exc:  # noqa: BLE001 - Sentry misconfiguration must never block startup
        app.logger.warning("[startup] Failed to initialise Sentry: %s", exc)


def configure_celery(app):
    """Binds the shared Celery instance (app/extensions.py) to this Flask
    app's config and wraps every task so it runs inside a Flask app
    context (needed for any task that touches the database via
    Flask-SQLAlchemy). Runs in 'eager' mode (synchronous, no broker/worker
    needed) unless CELERY_BROKER_URL is set - see config.py."""
    celery.conf.broker_url = app.config.get("CELERY_BROKER_URL") or None
    celery.conf.result_backend = app.config.get("CELERY_RESULT_BACKEND") or None
    celery.conf.task_always_eager = app.config.get("CELERY_TASK_ALWAYS_EAGER", True)
    celery.conf.task_eager_propagates = True
    # Explicit rather than relying on the (currently still-retrying) default:
    # Celery 6.0 changes what an unset value means here, so a future Celery
    # upgrade would otherwise silently stop retrying a broker connection
    # made at worker startup - turning a transient "Redis/Postgres isn't
    # ready yet" race during `docker compose up` into a hard crash instead
    # of the graceful retry-with-backoff seen today.
    celery.conf.broker_connection_retry_on_startup = True

    class ContextTask(celery.Task):
        def __call__(self, *args, **kwargs):
            # In eager mode (the default) a task runs inside the caller's
            # request. Reuse that app context instead of nesting a second
            # one: leaving a nested context triggers teardown_appcontext,
            # which would remove the request's own SQLAlchemy session out
            # from under it.
            if has_app_context():
                return self.run(*args, **kwargs)
            with app.app_context():
                return self.run(*args, **kwargs)

    celery.Task = ContextTask

    # Import task definitions now so they register with this configured
    # Celery instance (both in eager mode and when a real worker imports
    # this same factory via celery_worker.py).
    # NOTE: use importlib rather than `import app.tasks`. A plain `import
    # app.tasks` inside this function binds the *local* name `app` to the
    # top-level package, silently replacing the Flask instance that
    # ContextTask.__call__ closes over - after which every Celery task
    # (including eager-mode ones) died with "module 'app' has no attribute
    # 'app_context'".
    with app.app_context():
        importlib.import_module("app.tasks")
        importlib.import_module("app.services.email_service")  # registers transactional email task


def register_blueprints(app):
    from app.routes.auth import auth_bp
    from app.routes.profile import profile_bp
    from app.routes.semesters import semesters_bp
    from app.routes.units import units_bp
    from app.routes.topics import topics_bp
    from app.routes.pdf_routes import pdf_bp
    from app.routes.schedule import schedule_bp
    from app.routes.quiz import quiz_bp
    from app.routes.analytics import analytics_bp
    from app.routes.reports import reports_bp
    from app.routes.notifications_routes import notifications_bp
    from app.routes.admin import admin_bp
    from app.routes.superadmin import superadmin_bp
    from app.routes.avatars import avatars_bp
    from app.routes.announcements import announcements_bp
    from app.routes.system_health import system_health_bp
    from app.routes.monitor import monitor_bp
    from app.routes.configuration import configuration_bp
    from app.routes.maintenance_routes import maintenance_bp
    from app.routes.payments import payments_bp
    from app.routes.availability import availability_bp
    from app.routes.issues import issues_bp
    from app.routes.subscription_admin import subscription_admin_bp
    from app.routes.payment_reports import payment_reports_bp
    from app.routes.intelligence import intelligence_bp
    from app.routes.decision_engine import decision_bp
    from app.routes.v13 import v13_bp
    from app.routes.internal import internal_bp
    from app.routes.privacy import privacy_bp
    from app.routes.pilot import pilot_bp

    for bp in (
        auth_bp, profile_bp, semesters_bp, units_bp, topics_bp, pdf_bp,
        schedule_bp, quiz_bp, analytics_bp, reports_bp, notifications_bp,
        admin_bp, superadmin_bp, avatars_bp, announcements_bp, system_health_bp,
        monitor_bp, configuration_bp, maintenance_bp, payments_bp, availability_bp, issues_bp,
        subscription_admin_bp, payment_reports_bp, intelligence_bp, decision_bp, v13_bp, internal_bp, privacy_bp, pilot_bp,
    ):
        app.register_blueprint(bp)


def register_error_handlers(app):
    @app.errorhandler(404)
    def not_found(e):
        return jsonify({"error": "The requested resource was not found."}), 404

    @app.errorhandler(413)
    def too_large(e):
        return jsonify({"error": "File is too large. Maximum upload size is 20MB."}), 413

    @app.errorhandler(500)
    def server_error(e):
        return jsonify({"error": "An unexpected server error occurred."}), 500

    @app.errorhandler(503)
    def maintenance(e):
        return jsonify({"error": str(e.description) if hasattr(e, "description") else "Service temporarily unavailable."}), 503

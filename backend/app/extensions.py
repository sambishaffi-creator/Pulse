from flask_sqlalchemy import SQLAlchemy
from flask_cors import CORS
from flask_migrate import Migrate
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from celery import Celery

db = SQLAlchemy()
migrate = Migrate()
cors = CORS()

# Global rate limiter - protects against brute-force login attempts,
# registration spam, and password-reset abuse from bots/scripts hitting the
# API directly (independent of the per-account lockout in FR-AUTH-08).
# Keyed by remote IP address by default. Storage backend is "memory://" by
# default (fine for a single instance) or Redis (RATELIMIT_STORAGE_URI) once
# running more than one backend instance, so limits are enforced
# consistently across all of them rather than reset per-instance.
limiter = Limiter(key_func=get_remote_address)

# Background task queue for anything too slow to run inline during an HTTP
# request (PDF text extraction + question generation being the main one -
# see app/tasks.py). Runs in "eager" mode (synchronous, in the same
# process, no Redis/worker needed) unless CELERY_BROKER_URL is configured,
# so the system keeps working out-of-the-box with zero extra infrastructure
# and only needs a real broker + worker process once you want PDF uploads
# to stop blocking the request thread at scale.
celery = Celery(__name__)

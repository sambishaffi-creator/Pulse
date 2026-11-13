"""
Entry point for a real Celery worker process (only needed once
CELERY_BROKER_URL is set - see config.py and the README). Run with:

    celery -A celery_worker.celery worker --loglevel=info

In the default zero-config setup (no CELERY_BROKER_URL), tasks run eagerly
in-process and this file/command is never needed at all.
"""
import os
from app import create_app
from app.extensions import celery

flask_app = create_app(os.environ.get("FLASK_ENV", "production"))
flask_app.app_context().push()

# The worker keeps ONE long-lived app context, so SQLAlchemy's session would
# otherwise live across tasks. After any database error the session is left in an
# aborted transaction ("current transaction is aborted..."), and every later task in
# that process would fail until the worker was restarted. Give each task a clean
# session and release it afterwards.
from celery.signals import task_postrun, task_prerun  # noqa: E402
from app.extensions import db  # noqa: E402


@task_prerun.connect
def _start_clean(**_kwargs):
    db.session.rollback()


@task_postrun.connect
def _release_session(**_kwargs):
    db.session.remove()
# Periodically drain the durable email outbox. Running beat inside this worker
# keeps deployment to a single worker process simple; the task is idempotent.
celery.conf.beat_schedule = {
    "drain-email-outbox-every-minute": {
        "task": "drain_email_outbox",
        "schedule": 60.0,
    },
    "reconcile-pending-payments-every-5-minutes": {
        "task": "reconcile_pending_payments",
        "schedule": 300.0,
    },
    "embed-new-fragments-every-10-minutes": {
        "task": "embed_new_fragments",
        "schedule": 600.0,
    },
    "session-reminders-every-5-minutes": {
        "task": "process_session_reminders",
        "schedule": 300.0,
    },
    "purge-unverified-accounts-daily": {
        "task": "purge_unverified_accounts",
        "schedule": 86400.0,
    },
    "expire-stale-pending-payments-hourly": {
        "task": "expire_stale_pending_payments",
        "schedule": 3600.0,
    },
}

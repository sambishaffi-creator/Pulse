"""Scheduled-jobs endpoint for hosts without a background worker.

On the full setup a Celery worker and beat scheduler run these jobs. A free web-only
host has neither, so an outside scheduler (for example cron-job.org, free) can call
this URL every 5 minutes instead. It also keeps a sleeping free service awake.

The URL contains a long secret (CRON_SECRET). Without that secret the endpoint
does not exist as far as callers can tell.
"""
import hmac
import logging

from flask import Blueprint, current_app, jsonify

from app.extensions import limiter

internal_bp = Blueprint("internal", __name__, url_prefix="/api/internal")
log = logging.getLogger(__name__)


def _run(name, fn):
    """One failing job must not stop the others, and must not leave the session broken."""
    from app.extensions import db
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001
        db.session.rollback()
        log.exception("[cron] job %s failed", name)
        return {"error": type(exc).__name__}


@internal_bp.route("/cron/<secret>", methods=["GET", "POST"])
@limiter.limit("30 per hour")
def run_scheduled_jobs(secret):
    expected = str(current_app.config.get("CRON_SECRET") or "")
    if len(expected) < 24 or not hmac.compare_digest(secret, expected):
        return jsonify({"error": "Not found."}), 404
    from app.services import email_service, payment_service, pilot_service, semantic_service
    from app.services.session_reminders import process_all_pending
    from app import tasks
    jobs = {
        "reconcile_payments": payment_service.reconcile_pending_payments,
        "expire_stale_payments": payment_service.expire_stale_pending,
        "session_reminders": process_all_pending,
        "purge_unverified_and_old_sessions": tasks.purge_unverified_accounts_task,
        "drain_email_outbox": email_service.drain_email_outbox,
        "cleanup_old_email_data": email_service.cleanup_email_data,
        "pilot_readiness_snapshots": pilot_service.snapshot_job,
    }
    if semantic_service.embeddings_enabled():
        jobs["embed_new_passages"] = lambda: tasks.embed_new_fragments_task(limit=50)
    results = {name: _run(name, fn) for name, fn in jobs.items()}
    # Remembered in memory so the Super Administrator's Configuration screen can show when the jobs last ran.
    from app.utils.time_utils import utcnow
    current_app.config["LAST_CRON_RUN"] = {
        "at": utcnow(),
        "failed_jobs": [name for name, r in results.items() if isinstance(r, dict) and "error" in r],
    }
    return jsonify({"ran": results})

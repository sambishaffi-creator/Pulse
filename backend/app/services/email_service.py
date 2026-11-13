"""Production transactional email orchestration for StudyPulse.

The service uses a durable database outbox plus Celery for retries. Critical
messages are attempted immediately as well as queued; non-critical messages
are queued and can be delivered by the worker. No authentication secret,
password, hidden quiz content, or OTP is ever persisted in the outbox.
"""
import hashlib
import html
import secrets
from datetime import datetime, timedelta
from app.utils.time_utils import utcnow
from flask import current_app

from app.extensions import db, celery
from app.models import EmailOutbox, EmailVerificationChallenge, User, Role
from app.services.mail_service import send_email

# email-validator is not in the project's dependency set; keep runtime use
# optional by validating syntactically in the route and not importing this
# helper. This line is removed during packaging by the patch below.

PREF_BY_CATEGORY = {
    "study_reminder": "email_study_reminders",
    "quiz_reminder": "email_quiz_reminders",
    "promotional": "email_promotional",
    "product": "email_product_announcements",
    "progress": "email_progress_summaries",
}


def _safe(value):
    return html.escape(str(value or ""))


def _layout(title, body):
    return f"""<!doctype html><html><body style=\"margin:0;background:#f5f7fb;font-family:Arial,sans-serif;color:#1A2947\">\n<div style=\"max-width:620px;margin:32px auto;background:#fff;border:1px solid #e5e7eb;border-radius:12px;overflow:hidden\">\n<div style=\"padding:20px 24px;background:#1A2947;color:#fff;font-size:20px;font-weight:700\">Study<span style=\"color:#F5A623\">Pulse</span></div>\n<div style=\"padding:28px 24px\"><h2 style=\"margin-top:0\">{_safe(title)}</h2>{body}</div>\n<div style=\"padding:16px 24px;color:#64748b;font-size:12px;border-top:1px solid #e5e7eb\">StudyPulse Adaptive Study Planner. This is a transactional message.</div>\n</div></body></html>"""


def _preference_allows(user, category, critical):
    if critical or not user:
        return True
    field = PREF_BY_CATEGORY.get(category)
    return True if not field else bool(getattr(user, field, True))


def _event_key(user_id, event_key):
    return f"{user_id or 'system'}:{event_key}"


def queue_email(*, recipient, subject, html_body, text_body=None, event_type, event_key,
                user_id=None, category="transactional", critical=False, immediate=False):
    """Create an idempotent outbox record and optionally attempt delivery now."""
    user = db.session.get(User, user_id) if user_id else None
    if user and not _preference_allows(user, category, critical):
        return None
    if user and not user.email_verified and not critical and event_type not in {"email_verification"}:
        return None

    full_key = _event_key(user_id, event_key)
    existing = EmailOutbox.query.filter_by(event_key=full_key).first()
    if existing:
        return existing

    row = EmailOutbox(
        user_id=user_id, recipient=recipient, subject=subject, html_body=html_body,
        text_body=text_body, event_type=event_type, event_key=full_key,
        category=category, critical=critical, status="pending", next_attempt_at=utcnow(),
    )
    db.session.add(row)
    db.session.commit()

    if immediate:
        deliver_email_outbox(row.id)
    else:
        try:
            send_email_outbox_task.delay(row.id)
        except Exception as exc:  # worker outage must never break the user request
            current_app.logger.warning("[email] Queue dispatch failed; outbox %s remains pending: %s", row.id, exc)
    return row


def deliver_email_outbox(outbox_id):
    row = db.session.get(EmailOutbox, outbox_id)
    if not row or row.status == "sent":
        return True
    now = utcnow()
    if row.next_attempt_at and row.next_attempt_at > now:
        return False
    try:
        ok = send_email(row.recipient, row.subject, row.html_body, row.text_body)
    except Exception as exc:  # defensive: provider failures are retriable
        ok = False
        row.last_error = str(exc)[:1000]
    row.attempts = (row.attempts or 0) + 1
    if ok:
        row.status = "sent"
        row.sent_at = utcnow()
        row.last_error = None
        row.next_attempt_at = None
    else:
        row.status = "pending" if row.attempts < current_app.config.get("EMAIL_MAX_ATTEMPTS", 6) else "failed"
        delay = min(3600, 30 * (2 ** max(0, row.attempts - 1)))
        row.next_attempt_at = utcnow() + timedelta(seconds=delay) if row.status == "pending" else None
    db.session.commit()
    return ok


@celery.task(name="cleanup_email_data")
def cleanup_email_data():
    """Keep transient verification challenges and old sent mail bounded."""
    now = utcnow()
    EmailVerificationChallenge.query.filter(
        (EmailVerificationChallenge.expires_at < now - timedelta(days=1)) |
        (EmailVerificationChallenge.consumed_at < now - timedelta(days=1))
    ).delete(synchronize_session=False)
    EmailOutbox.query.filter(EmailOutbox.status.in_(["sent", "failed"]),
                             EmailOutbox.created_at < now - timedelta(days=90)).delete(synchronize_session=False)
    db.session.commit()
    return {"cleaned": True}


@celery.task(name="drain_email_outbox")
def drain_email_outbox():
    """Best-effort durable outbox sweeper used by Celery Beat."""
    now = utcnow()
    rows = (EmailOutbox.query.filter(EmailOutbox.status == "pending",
                                     (EmailOutbox.next_attempt_at.is_(None)) | (EmailOutbox.next_attempt_at <= now))
            .order_by(EmailOutbox.created_at.asc()).limit(25).all())
    sent = 0
    for row in rows:
        if deliver_email_outbox(row.id):
            sent += 1
    return {"processed": len(rows), "sent": sent}


@celery.task(name="send_email_outbox", bind=True, max_retries=5)
def send_email_outbox_task(self, outbox_id):
    try:
        ok = deliver_email_outbox(outbox_id)
        row = db.session.get(EmailOutbox, outbox_id)
        if not ok and row and row.status == "pending":
            raise self.retry(countdown=max(30, int((row.next_attempt_at - utcnow()).total_seconds())))
        return {"sent": bool(ok), "outbox_id": outbox_id}
    except self.MaxRetriesExceededError:
        raise
    except Exception as exc:
        current_app.logger.warning("[email] Outbox delivery error for %s: %s", outbox_id, exc)
        raise self.retry(exc=exc, countdown=60)


def generate_verification_otp(user):
    # Invalidate all previous live challenges before creating the replacement.
    now = utcnow()
    EmailVerificationChallenge.query.filter_by(user_id=user.id, consumed_at=None).update({"consumed_at": now})
    otp = f"{secrets.randbelow(1_000_000):06d}"
    digest = hashlib.sha256(otp.encode("utf-8")).hexdigest()
    challenge = EmailVerificationChallenge(
        user_id=user.id,
        otp_hash=digest,
        expires_at=now + timedelta(minutes=current_app.config.get("EMAIL_OTP_TTL_MINUTES", 10)),
        attempts=0,
    )
    db.session.add(challenge)
    db.session.commit()
    return otp, challenge


def send_verification_otp(user, otp, challenge_id):
    name = _safe(user.name)
    ttl = current_app.config.get("EMAIL_OTP_TTL_MINUTES", 10)
    body = _layout("Verify your StudyPulse email", f"""
    <p>Hi {name},</p><p>Use the verification code below to activate your StudyPulse account:</p>
    <div style=\"font-size:32px;letter-spacing:8px;font-weight:700;background:#f8fafc;padding:18px;text-align:center;border-radius:8px\">{_safe(otp)}</div>
    <p>This code expires in {ttl} minutes and can be used once.</p>
    <p>If you did not create this account, you can ignore this message.</p>""")
    text = f"Your StudyPulse email verification code is {otp}. It expires in {ttl} minutes and can be used once."
    # The OTP itself is intentionally not stored in the outbox. It is placed
    # in the provider payload only by this immediate delivery path.
    return _send_raw_verification(user.email, "Verify your StudyPulse email", body, text)


def _send_raw_verification(recipient, subject, html_body, text_body):
    # Verification must not be persisted in the generic outbox because that
    # would retain a live authentication secret. The provider call is the only
    # place where the plaintext OTP exists outside process memory.
    return send_email(recipient, subject, html_body, text_body)


def send_verification_confirmation(user):
    body = _layout("Email verified", f"<p>Hi {_safe(user.name)},</p><p>Your StudyPulse email has been verified successfully. You can now sign in and use your account.</p><p>Your account is now ready for study planning, material uploads and quizzes.</p>")
    return queue_email(recipient=user.email, subject="Your StudyPulse email is verified", html_body=body,
                       text_body="Your StudyPulse email has been verified successfully.", event_type="email_verified",
                       event_key=f"email-verified-{user.id}-{int(utcnow().timestamp())}", user_id=user.id,
                       critical=True, immediate=True)


def send_registration_admin_alert(user):
    admins = User.query.filter(User.role.in_([Role.ADMIN, Role.SUPERADMIN]), User.is_active.is_(True), User.email_verified.is_(True)).all()
    for admin in admins:
        body = _layout("New student registration", f"<p>A new StudyPulse student account has been created.</p><p><strong>Name:</strong> {_safe(user.name)}<br><strong>Email:</strong> {_safe(user.email)}</p>")
        queue_email(recipient=admin.email, subject="New StudyPulse student registration", html_body=body,
                    text_body=f"New StudyPulse student registration: {user.name} ({user.email}).",
                    event_type="new_registration", event_key=f"new-registration-{user.id}", user_id=admin.id,
                    critical=False, immediate=False)


def send_account_event(user, event_type, title, message, *, critical=True, event_key=None):
    body = _layout(title, f"<p>Hi {_safe(user.name)},</p><p>{_safe(message)}</p>")
    return queue_email(recipient=user.email, subject=f"StudyPulse: {title}", html_body=body,
                       text_body=message, event_type=event_type, event_key=event_key or f"{event_type}-{user.id}-{int(utcnow().timestamp())}",
                       user_id=user.id, critical=critical, immediate=True)


def send_event_email(user, event_type, title, message, *, category="transactional", critical=False, event_key=None):
    body = _layout(title, f"<p>Hi {_safe(user.name)},</p><p>{_safe(message)}</p>")
    return queue_email(recipient=user.email, subject=f"StudyPulse: {title}", html_body=body,
                       text_body=message, event_type=event_type, event_key=event_key or f"{event_type}-{user.id}-{int(utcnow().timestamp())}",
                       user_id=user.id, category=category, critical=critical, immediate=False)

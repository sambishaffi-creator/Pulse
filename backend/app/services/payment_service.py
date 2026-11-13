"""Single place where a payment outcome is applied.

Both the Safaricom callback and the periodic reconciliation job call
`apply_payment_result`, so a payment is finalised the same way (and at most
once) regardless of which path learned the outcome first.
"""
import logging
import re
from datetime import timedelta

from flask import current_app

from app.extensions import db
from app.models import Payment, Subscription, SubscriptionPlan, User, Role
from app.services.email_service import send_event_email
from app.services.notifications import notify
from app.utils.time_utils import utcnow

log = logging.getLogger(__name__)

PENDING_GRACE = timedelta(minutes=3)     # give the normal callback time to arrive first
PENDING_GIVE_UP = timedelta(hours=24)    # after this a payment can no longer succeed


def normalize_msisdn(raw):
    """Return a Kenyan number as 254XXXXXXXXX (digits only)."""
    digits = re.sub(r"\D", "", raw or "")
    if digits.startswith("254"):
        return digits
    if digits.startswith("0"):
        return "254" + digits[1:]
    return "254" + digits


def _alert_admins(message):
    for admin_id, in db.session.query(User.id).filter(User.role.in_([Role.ADMIN, Role.SUPERADMIN]), User.is_active.is_(True)).all():
        notify(admin_id, message, "system")


def apply_payment_result(payment, result_code, result_desc, values=None, payload=None, require_details=False):
    """Apply an STK outcome to `payment`. Caller commits.

    Returns "success", "failed", "review" or "noop". The caller should have
    loaded `payment` with `with_for_update()` so concurrent callbacks/jobs
    for the same payment serialise on the row.

    require_details=True is used for Safaricom's callback: a genuine success always carries the amount and the
    M-Pesa receipt, so a "success" without them (which is what a forged callback would look like) is parked for
    review instead of granting a subscription. The reconciler passes False: Safaricom's status query has no details.
    """
    # Only a pending (or previously timed-out) payment can still change state.
    if payment.status not in ("pending", "failed"):
        return "noop"
    if payment.status == "failed" and str(result_code) != "0":
        return "noop"

    if payload is not None:
        import json
        payment.raw_callback = json.dumps(payload)[:5000]
    payment.result_description = (result_desc or "")[:255]
    values = values or {}
    subscription = db.session.get(Subscription, payment.subscription_id) if payment.subscription_id else None

    if str(result_code) == "0":
        callback_amount = values.get("Amount")
        callback_phone = str(values.get("PhoneNumber", ""))
        amount_ok = True
        if callback_amount is not None:  # reconciliation queries carry no metadata
            try:
                amount_ok = int(float(callback_amount)) == int(payment.amount_kes)
            except (TypeError, ValueError):
                amount_ok = False
        phone_comparable = callback_phone.isdigit() and len(callback_phone) >= 12
        if phone_comparable and callback_phone != normalize_msisdn(payment.phone_number):
            amount_ok = False
        missing_details = require_details and (callback_amount is None or not values.get("MpesaReceiptNumber"))
        if missing_details:
            amount_ok = False
        if not amount_ok:
            # Money may have moved: do NOT mark failed (that hides it). Park for a human.
            payment.status = "review"
            payment.result_description = ("Callback reported success without the amount/receipt - needs manual review."
                                          if missing_details else "Callback amount/phone did not match the request - needs manual review.")
            log.error("[payments] payment %s needs review: %s", payment.id,
                      "callback had no amount/receipt" if missing_details else "callback amount/phone mismatch")
            _alert_admins(f"Payment #{payment.id} needs manual review (callback did not match the request).")
            return "review"

        payment.status = "success"
        payment.mpesa_receipt = str(values.get("MpesaReceiptNumber") or "reconciled")[:50]
        if subscription:
            plan = db.session.get(SubscriptionPlan, subscription.plan_id)
            now = utcnow()
            # Renewing early must not forfeit days that are already paid for.
            latest = (db.session.query(db.func.max(Subscription.expires_at))
                      .filter(Subscription.user_id == payment.user_id, Subscription.status == "active",
                              Subscription.id != subscription.id).scalar())
            start = latest if latest and latest > now else now
            subscription.status = "active"
            subscription.starts_at = start
            subscription.expires_at = start + timedelta(days=plan.duration_days if plan else 30)
            notify(payment.user_id, "Payment received - your subscription is now active.", "subscription",
                   email_event_key=f"payment-success-{payment.id}")
            user = db.session.get(User, payment.user_id)
            if user:
                send_event_email(user, "payment_success", "Subscription activated",
                                 f"Your payment of KES {payment.amount_kes} was received and your "
                                 f"{plan.name if plan else 'StudyPulse'} subscription is now active.",
                                 event_key=f"payment-success-email-{payment.id}")
        return "success"

    payment.status = "failed"
    if subscription and subscription.status == "pending":
        subscription.status = "cancelled"
    notify(payment.user_id, f"Payment was not completed: {result_desc}", "subscription",
           email_event_key=f"payment-failed-{payment.id}")
    user = db.session.get(User, payment.user_id)
    if user:
        send_event_email(user, "payment_failed", "Payment not completed",
                         f"Your StudyPulse payment was not completed. Details: {result_desc}",
                         critical=True, event_key=f"payment-failed-email-{payment.id}")
    return "failed"


def reconcile_pending_payments(limit=50):
    """Ask Safaricom about payments whose callback never arrived."""
    from app.services.daraja_service import query_transaction_status, DarajaError
    now = utcnow()
    candidates = (Payment.query.filter(Payment.status == "pending", Payment.checkout_request_id.isnot(None),
                                       Payment.created_at <= now - PENDING_GRACE,
                                       Payment.created_at >= now - PENDING_GIVE_UP)
                  .order_by(Payment.created_at.asc()).limit(limit).all())
    stats = {"checked": 0, "success": 0, "failed": 0, "still_pending": 0, "errors": 0}
    for candidate in candidates:
        stats["checked"] += 1
        try:
            result = query_transaction_status(candidate.checkout_request_id)
        except (DarajaError, Exception) as exc:  # network/provider trouble: retry next run
            log.warning("[payments] reconcile query failed for payment %s: %s", candidate.id, exc)
            stats["errors"] += 1
            continue
        code = result.get("ResultCode")
        if code is None or "errorCode" in result:  # Safaricom: still processing / not found yet
            stats["still_pending"] += 1
            continue
        payment = Payment.query.filter_by(id=candidate.id).with_for_update().first()
        outcome = apply_payment_result(payment, code, result.get("ResultDesc"), values={}, payload={"reconciled": result})
        db.session.commit()
        stats[outcome if outcome in stats else "errors"] += 1
    return stats


def expire_stale_pending(now=None):
    """Close out payments/subscriptions that can no longer complete."""
    now = now or utcnow()
    cutoff = now - PENDING_GIVE_UP
    stale_payments = Payment.query.filter(Payment.status == "pending", Payment.created_at < cutoff).all()
    for payment in stale_payments:
        payment.status = "failed"
        payment.result_description = "Timed out waiting for confirmation."
        sub = db.session.get(Subscription, payment.subscription_id) if payment.subscription_id else None
        if sub and sub.status == "pending":
            sub.status = "cancelled"
    orphans = Subscription.query.filter(Subscription.status == "pending", Subscription.created_at < cutoff).all()
    for sub in orphans:
        sub.status = "cancelled"
    db.session.commit()
    return {"payments": len(stale_payments), "subscriptions": len(orphans)}

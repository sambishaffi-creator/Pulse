"""
Payment routes (M-Pesa via Safaricom Daraja).

POST /api/payments/stkpush   - student-initiated, requires login.
POST /api/payments/callback  - Safaricom-initiated. Deliberately NOT behind
    @login_required (Safaricom's servers don't have a student JWT) - instead
    trust is established by the URL being a long, unguessable, dedicated
    callback path plus (optionally) an IP allow-list of Safaricom's
    published callback IP ranges in production. Every callback is logged
    verbatim to Payment.raw_callback regardless of outcome, for
    reconciliation.
GET  /api/payments/plans     - list available subscription plans.
GET  /api/payments/my-subscription - the current student's subscription status.
"""
import json
from datetime import datetime, timedelta
from app.utils.time_utils import utcnow
import hmac
import re
from flask import Blueprint, request, jsonify, g, current_app
from app.utils.validators import coerce_id
from app.extensions import db, limiter
from app.models import SubscriptionPlan, Subscription, Payment
from app.utils.auth_utils import login_required
from app.services.daraja_service import initiate_stk_push, DarajaError
from app.services.payment_service import apply_payment_result, normalize_msisdn as _normalize_msisdn_impl
from app.services.notifications import notify
from app.services.email_service import send_event_email

payments_bp = Blueprint("payments", __name__, url_prefix="/api/payments")



def _normalize_msisdn(raw):
    return _normalize_msisdn_impl(raw)

@payments_bp.get("/plans")
@login_required
def list_plans():
    plans = SubscriptionPlan.query.filter_by(is_active=True).all()
    return jsonify({"plans": [p.as_dict() for p in plans]}), 200


@payments_bp.get("/my-subscription")
@login_required
def my_subscription():
    sub = (
        Subscription.query.filter_by(user_id=g.current_user.id, status="active")
        .order_by(Subscription.expires_at.desc())
        .first()
    )
    if sub and sub.expires_at and sub.expires_at <= utcnow():
        sub.status = "expired"
        db.session.commit()
        send_event_email(g.current_user, "subscription_expired", "Subscription expired", "Your StudyPulse premium subscription has expired. You can renew from the Payments page.", critical=True, event_key=f"subscription-expired-{sub.id}")
        sub = None
    return jsonify({"subscription": sub.as_dict() if sub else None}), 200


@payments_bp.post("/stkpush")
@login_required
@limiter.limit("10 per hour")
def start_stk_push():
    data = request.get_json(silent=True) or {}
    plan_id = coerce_id(data.get("plan_id"))
    phone_number = (data.get("phone_number") or "").strip()

    if not re.fullmatch(r"(?:\+?254|0)?[17]\d{8}", phone_number.replace(" ", "")):
        return jsonify({"error": "Enter a valid Kenyan mobile number."}), 400

    plan = SubscriptionPlan.query.filter_by(id=plan_id, is_active=True).first()
    if not plan:
        return jsonify({"error": "Selected plan not found."}), 404

    in_flight = (Payment.query.filter(Payment.user_id == g.current_user.id, Payment.status == "pending",
                                      Payment.created_at > utcnow() - timedelta(minutes=3)).first())
    if in_flight:
        return jsonify({"error": "A payment is already in progress. Complete it on your phone or wait a few minutes."}), 429

    subscription = Subscription(user_id=g.current_user.id, plan_id=plan.id, status="pending")
    db.session.add(subscription)
    db.session.flush()

    payment = Payment(
        user_id=g.current_user.id, subscription_id=subscription.id,
        amount_kes=plan.price_kes, phone_number=_normalize_msisdn(phone_number), status="pending",
    )
    db.session.add(payment)
    db.session.commit()

    try:
        result = initiate_stk_push(
            phone_number=phone_number,
            amount=int(plan.price_kes),
            account_reference=f"StudyPulse-{g.current_user.id}",
            transaction_desc=f"StudyPulse {plan.name}",
        )
    except DarajaError as e:
        payment.status = "failed"
        payment.result_description = str(e)[:255]
        subscription.status = "cancelled"
        db.session.commit()
        return jsonify({"error": f"Could not start payment: {e}"}), 502

    payment.merchant_request_id = result.get("MerchantRequestID")
    payment.checkout_request_id = result.get("CheckoutRequestID")
    db.session.commit()

    return jsonify({
        "message": "Check your phone and enter your M-Pesa PIN to complete payment.",
        "payment_id": payment.id,
        "checkout_request_id": payment.checkout_request_id,
    }), 202


@payments_bp.get("/status/<int:payment_id>")
@login_required
def payment_status(payment_id):
    payment = Payment.query.filter_by(id=payment_id, user_id=g.current_user.id).first()
    if not payment:
        return jsonify({"error": "Payment not found."}), 404
    return jsonify({"payment": payment.as_dict()}), 200


def _ip_allowed(address, allowed):
    """True if `address` equals, or falls inside, any allowed IP or CIDR range."""
    import ipaddress
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    for entry in allowed:
        try:
            if ip in ipaddress.ip_network(entry, strict=False):
                return True
        except ValueError:
            continue          # a malformed entry must not open or crash the endpoint
    return False


def _safaricom_confirms(checkout_request_id):
    """Ask Safaricom directly whether this payment succeeded, so a forged callback cannot grant a subscription."""
    from app.services.daraja_service import query_transaction_status
    try:
        answer = query_transaction_status(checkout_request_id, timeout=8)
    except Exception as exc:                                    # network trouble: the reconciler will retry
        current_app.logger.warning("[payments] could not confirm %s with Safaricom yet: %s", checkout_request_id, exc)
        return False
    confirmed = "errorCode" not in answer and str(answer.get("ResultCode")) == "0"
    if not confirmed:
        current_app.logger.warning("[payments] callback for %s said success but Safaricom answered %s",
                                   checkout_request_id, str(answer.get("ResultCode") or answer.get("errorCode")))
    return confirmed


@payments_bp.post("/callback/<callback_secret>")
@limiter.limit("60 per minute")
def daraja_callback(callback_secret):
    """Safaricom calls this asynchronously with the outcome of an STK push.

    Trust comes from (1) the long unguessable secret in the path, (2) an optional
    allow-list of Safaricom source IPs (DARAJA_CALLBACK_ALLOWED_IPS), and (3) the
    fact that the checkout id must match a payment we started and the amount and
    phone must match the request. It returns the acknowledgement Safaricom
    expects whenever the request is authentic, so it does not retry forever.
    """
    expected = current_app.config.get("DARAJA_CALLBACK_SECRET", "")
    if not expected or not hmac.compare_digest(callback_secret, expected):
        return jsonify({"ResultCode": 1, "ResultDesc": "Rejected"}), 403
    allowed = [ip.strip() for ip in str(current_app.config.get("DARAJA_CALLBACK_ALLOWED_IPS", "")).split(",") if ip.strip()]
    if allowed and not _ip_allowed(request.remote_addr or "", allowed):
        current_app.logger.warning("[payments] callback from non-allow-listed address %s", request.remote_addr)
        return jsonify({"ResultCode": 1, "ResultDesc": "Rejected"}), 403

    payload = request.get_json(silent=True) or {}
    stk_callback = (payload.get("Body") or {}).get("stkCallback") or {}
    checkout_request_id = stk_callback.get("CheckoutRequestID")
    if checkout_request_id:
        payment = Payment.query.filter_by(checkout_request_id=checkout_request_id).with_for_update().first()
        if payment:
            items = ((stk_callback.get("CallbackMetadata") or {}).get("Item")) or []
            values = {item.get("Name"): item.get("Value") for item in items if isinstance(item, dict)}
            if (str(stk_callback.get("ResultCode")) == "0" and payment.status == "pending"
                    and current_app.config.get("DARAJA_CONFIRM_CALLBACKS") and current_app.config.get("DARAJA_CONSUMER_KEY")
                    and not _safaricom_confirms(checkout_request_id)):
                # Not confirmed (Safaricom slow, or it disagrees with the callback): grant nothing now. The payment stays
                # pending and the reconciliation job asks Safaricom again within minutes.
                payment.result_description = "Waiting for Safaricom to confirm the payment."
                db.session.commit()
                return jsonify({"ResultCode": 0, "ResultDesc": "Accepted"}), 200
            apply_payment_result(payment, stk_callback.get("ResultCode"), stk_callback.get("ResultDesc"), values, payload, require_details=True)
            db.session.commit()
    return jsonify({"ResultCode": 0, "ResultDesc": "Accepted"}), 200

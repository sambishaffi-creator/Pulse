import math
from datetime import datetime, timedelta
from app.utils.time_utils import utcnow
from flask import Blueprint, request, jsonify, g
from app.extensions import db
from app.models import User, Role, Subscription, SubscriptionPlan, Discount, UserDiscount
from app.utils.auth_utils import superadmin_required
from app.services.notifications import notify
from app.services.audit import log_action

subscription_admin_bp = Blueprint("subscription_admin", __name__, url_prefix="/api/superadmin/subscriptions")


def _parse_iso(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
    except (TypeError, ValueError):
        return None


@subscription_admin_bp.get("/users")
@superadmin_required
def subscription_users():
    paying = request.args.get("paying")
    # Capped as a safety net against an unbounded pull; see the matching
    # note on /superadmin/users.
    users = User.query.order_by(User.created_at.desc()).limit(2000).all()
    now = utcnow()

    # Batch-fetch subscriptions and discount grants instead of querying per
    # user in the loop below - the previous version issued two extra
    # queries per user (a subscription lookup and a discount-grants
    # lookup), so this endpoint made roughly 2N+1 round trips for N users.
    user_ids = [u.id for u in users]
    active_sub_by_user = {}
    grants_by_user = {}
    if user_ids:
        active_subs = (Subscription.query
                        .filter(Subscription.user_id.in_(user_ids), Subscription.status == "active")
                        .order_by(Subscription.user_id, Subscription.expires_at.desc())
                        .all())
        for sub in active_subs:
            # Rows for the same user are grouped together (ordered by
            # user_id) and, within a user, sorted by expires_at desc, so the
            # first one seen per user is the one `.order_by(...).first()`
            # would have returned in the original per-user query.
            active_sub_by_user.setdefault(sub.user_id, sub)
        for grant in UserDiscount.query.filter(UserDiscount.user_id.in_(user_ids)).all():
            grants_by_user.setdefault(grant.user_id, []).append(grant)

    output = []
    for user in users:
        sub = active_sub_by_user.get(user.id)
        status = "active" if sub and (not sub.expires_at or sub.expires_at > now) else "none"
        if sub and sub.expires_at and sub.expires_at <= now:
            status = "expired"
        if paying is not None:
            is_paying = status == "active"
            if (paying.lower() == "true") != is_paying:
                continue
        grants = grants_by_user.get(user.id, [])
        output.append({
            **user.to_dict(), "subscription_status": status,
            "subscription": sub.as_dict() if sub else None,
            "discount_grants": [g.as_dict() for g in grants],
        })
    return jsonify({"users": output}), 200


@subscription_admin_bp.get("/plans")
@superadmin_required
def list_plans():
    return jsonify({"plans": [p.as_dict() for p in SubscriptionPlan.query.order_by(SubscriptionPlan.price_kes).all()]}), 200


@subscription_admin_bp.post("/plans")
@superadmin_required
def create_plan():
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    try:
        price = float(data.get("price_kes"))
        duration = int(data.get("duration_days"))
    except (TypeError, ValueError):
        return jsonify({"error": "Price and duration must be valid numbers."}), 400
    if not name or len(name) > 100 or not math.isfinite(price) or not 0 <= price <= 1_000_000 or not 0 < duration <= 3650:
        return jsonify({"error": "Provide a plan name (max 100 chars), a finite price between 0 and 1,000,000 and a duration of 1-3650 days."}), 400
    plan = SubscriptionPlan(name=name, price_kes=price, duration_days=duration,
                            description=(data.get("description") or "").strip()[:255] or None,
                            is_active=bool(data.get("is_active", True)))
    db.session.add(plan)
    db.session.commit()
    log_action(g.current_user, "create_subscription_plan", "subscription_plan", plan.id, plan.name)
    return jsonify({"plan": plan.as_dict()}), 201


@subscription_admin_bp.patch("/plans/<int:plan_id>")
@superadmin_required
def update_plan(plan_id):
    plan = db.session.get(SubscriptionPlan, plan_id)
    if not plan:
        return jsonify({"error": "Plan not found."}), 404
    data = request.get_json(silent=True) or {}
    if "name" in data:
        if not isinstance(data["name"], str) or len(data["name"].strip()) > 100:
            return jsonify({"error": "Invalid plan name."}), 400
        if data["name"].strip(): plan.name = data["name"].strip()
    if "price_kes" in data:
        try:
            new_price = float(data["price_kes"])
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid plan price."}), 400
        if not math.isfinite(new_price) or not 0 <= new_price <= 1_000_000:
            return jsonify({"error": "Invalid plan price."}), 400
        plan.price_kes = new_price
    if "duration_days" in data:
        try: plan.duration_days = min(3650, max(1, int(data["duration_days"])))
        except (TypeError, ValueError): return jsonify({"error": "Invalid plan duration."}), 400
    if "description" in data: plan.description = (data["description"] or "")[:255]
    if "is_active" in data: plan.is_active = bool(data["is_active"])
    db.session.commit()
    return jsonify({"plan": plan.as_dict()}), 200


@subscription_admin_bp.delete("/plans/<int:plan_id>")
@superadmin_required
def delete_plan(plan_id):
    plan = db.session.get(SubscriptionPlan, plan_id)
    if not plan:
        return jsonify({"error": "Plan not found."}), 404
    if Subscription.query.filter_by(plan_id=plan.id).first():
        plan.is_active = False
        db.session.commit()
        return jsonify({"message": "Plan has existing subscriptions, so it was archived instead of deleted."}), 200
    db.session.delete(plan)
    db.session.commit()
    return jsonify({"message": "Plan deleted."}), 200


@subscription_admin_bp.get("/discounts")
@superadmin_required
def list_discounts():
    return jsonify({"discounts": [d.as_dict() for d in Discount.query.order_by(Discount.created_at.desc()).all()]}), 200


@subscription_admin_bp.post("/discounts")
@superadmin_required
def create_discount():
    data = request.get_json(silent=True) or {}
    try:
        percent = int(data.get("percent_off"))
        duration = data.get("duration_days")
        duration = int(duration) if duration not in (None, "") else None
    except (TypeError, ValueError):
        return jsonify({"error": "Discount percentage and duration must be valid numbers."}), 400
    if not 0 <= percent <= 100:
        return jsonify({"error": "percent_off must be between 0 and 100."}), 400
    code = (data.get("code") or "").strip().upper() or None
    if code and Discount.query.filter_by(code=code).first():
        return jsonify({"error": "That discount code already exists."}), 409
    if duration is not None and duration <= 0:
        return jsonify({"error": "duration_days must be positive."}), 400
    d = Discount(code=code, percent_off=percent, duration_days=duration, created_by=g.current_user.id,
                 is_active=bool(data.get("is_active", True)))
    db.session.add(d)
    db.session.commit()
    return jsonify({"discount": d.as_dict()}), 201


@subscription_admin_bp.patch("/discounts/<int:discount_id>")
@superadmin_required
def update_discount(discount_id):
    discount = db.session.get(Discount, discount_id)
    if not discount:
        return jsonify({"error": "Discount not found."}), 404
    data = request.get_json(silent=True) or {}
    if "percent_off" in data:
        try: discount.percent_off = max(0, min(100, int(data["percent_off"])))
        except (TypeError, ValueError): return jsonify({"error": "Invalid percent_off."}), 400
    if "duration_days" in data:
        try: discount.duration_days = int(data["duration_days"]) if data["duration_days"] not in (None, "") else None
        except (TypeError, ValueError): return jsonify({"error": "Invalid duration_days."}), 400
        if discount.duration_days is not None and discount.duration_days <= 0:
            return jsonify({"error": "duration_days must be positive."}), 400
    if "code" in data:
        code = (data["code"] or "").strip().upper() or None
        existing = Discount.query.filter(Discount.code == code, Discount.id != discount.id).first() if code else None
        if existing: return jsonify({"error": "That discount code already exists."}), 409
        discount.code = code
    if "is_active" in data: discount.is_active = bool(data["is_active"])
    db.session.commit()
    return jsonify({"discount": discount.as_dict()}), 200


@subscription_admin_bp.delete("/discounts/<int:discount_id>")
@superadmin_required
def delete_discount(discount_id):
    discount = db.session.get(Discount, discount_id)
    if not discount:
        return jsonify({"error": "Discount not found."}), 404
    discount.is_active = False
    db.session.commit()
    return jsonify({"message": "Discount archived."}), 200


@subscription_admin_bp.post("/discounts/<int:discount_id>/apply")
@superadmin_required
def apply_discount(discount_id):
    discount = db.session.get(Discount, discount_id)
    if not discount or not discount.is_active:
        return jsonify({"error": "Active discount template not found."}), 404
    data = request.get_json(silent=True) or {}
    ids = data.get("user_ids") or []
    if not isinstance(ids, list) or not ids:
        return jsonify({"error": "Provide at least one user_id."}), 400
    explicit_expiry = _parse_iso(data.get("expires_at"))
    if data.get("expires_at") and not explicit_expiry:
        return jsonify({"error": "expires_at must be a valid ISO datetime."}), 400
    expires = explicit_expiry or (utcnow() + timedelta(days=discount.duration_days) if discount.duration_days else None)
    granted = []
    for uid in ids:
        user = db.session.get(User, uid)
        if not user or user.role == Role.SUPERADMIN:
            continue
        row = UserDiscount(user_id=user.id, discount_id=discount.id, granted_by=g.current_user.id, expires_at=expires)
        db.session.add(row)
        granted.append(user.id)
    db.session.commit()
    for uid in granted:
        free_text = "free access" if discount.percent_off >= 100 else f"{discount.percent_off}% off"
        notify(uid, f"You have received a StudyPulse promotion: {free_text}." + (f" It expires {expires.isoformat()}." if expires else ""), "subscription")
    log_action(g.current_user, "apply_discount", "discount", discount.id, f"granted to {len(granted)} user(s)")
    return jsonify({"message": f"Promotion granted to {len(granted)} user(s).", "user_ids": granted}), 200

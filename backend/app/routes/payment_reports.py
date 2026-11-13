"""Super Administrator view of money: who has paid, how much, and the state of every payment.

Read-only. Amounts come from the `payments` table (what M-Pesa actually confirmed), never from the browser.
"""
import csv
import io
from collections import defaultdict
from datetime import timedelta

from flask import Blueprint, Response, g, jsonify, request
from sqlalchemy import func

from app.extensions import db
from app.models import Payment, Role, Subscription, SubscriptionPlan, User
from app.services.audit import log_action
from app.utils.auth_utils import superadmin_required
from app.utils.time_utils import utcnow

payment_reports_bp = Blueprint("payment_reports", __name__, url_prefix="/api/superadmin/payments")

STATUSES = ("success", "pending", "failed", "cancelled", "review")


def _money(value):
    return float(value or 0)


def _month_start(moment):
    return moment.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


@payment_reports_bp.get("/summary")
@superadmin_required
def summary():
    now = utcnow()
    students = User.query.filter(User.role == Role.STUDENT)
    total_students = students.count()

    ok = Payment.query.filter(Payment.status == "success")
    paid_ever = db.session.query(func.count(func.distinct(Payment.user_id))).filter(Payment.status == "success").scalar() or 0
    revenue_total = _money(db.session.query(func.sum(Payment.amount_kes)).filter(Payment.status == "success").scalar())
    month_start = _month_start(now)
    revenue_month = _money(db.session.query(func.sum(Payment.amount_kes)).filter(Payment.status == "success", Payment.created_at >= month_start).scalar())
    revenue_30d = _money(db.session.query(func.sum(Payment.amount_kes)).filter(Payment.status == "success", Payment.created_at >= now - timedelta(days=30)).scalar())

    active_users = db.session.query(func.count(func.distinct(Subscription.user_id))).filter(Subscription.status == "active", Subscription.expires_at > now).scalar() or 0
    expiring_7d = (db.session.query(func.count(func.distinct(Subscription.user_id)))
                   .filter(Subscription.status == "active", Subscription.expires_at > now, Subscription.expires_at <= now + timedelta(days=7)).scalar() or 0)

    by_status = {s: 0 for s in STATUSES}
    for status, count in db.session.query(Payment.status, func.count(Payment.id)).group_by(Payment.status).all():
        by_status[status] = count

    # Revenue per plan (via the subscription each successful payment activated) and per month for the last 6 months.
    plan_rows = (db.session.query(SubscriptionPlan.name, func.count(Payment.id), func.sum(Payment.amount_kes))
                 .join(Subscription, Subscription.plan_id == SubscriptionPlan.id)
                 .join(Payment, Payment.subscription_id == Subscription.id)
                 .filter(Payment.status == "success").group_by(SubscriptionPlan.name).all())
    by_plan = [{"plan": name, "payments": count, "revenue_kes": _money(total)} for name, count, total in plan_rows]

    months = defaultdict(float)
    since = _month_start(now - timedelta(days=31 * 5))
    for created, amount in db.session.query(Payment.created_at, Payment.amount_kes).filter(Payment.status == "success", Payment.created_at >= since).all():
        months[created.strftime("%Y-%m")] += _money(amount)
    labels, cursor = [], _month_start(now)
    for _ in range(6):
        labels.append(cursor.strftime("%Y-%m")); cursor = _month_start(cursor - timedelta(days=1))
    monthly = [{"month": m, "revenue_kes": round(months.get(m, 0.0), 2)} for m in reversed(labels)]

    conversion = round(100 * paid_ever / total_students, 1) if total_students else 0.0
    statement = (
        f"{paid_ever} of {total_students} students have paid at least once ({conversion}%). "
        f"{active_users} have an active subscription now"
        + (f", {expiring_7d} of them expiring within 7 days" if expiring_7d else "")
        + f". KES {revenue_total:,.0f} collected in total, KES {revenue_month:,.0f} this month."
        + (f" {by_status['review']} payment(s) need your review." if by_status["review"] else "")
        + (f" {by_status['pending']} payment(s) are still waiting for M-Pesa." if by_status["pending"] else "")
    )
    return jsonify({
        "statement": statement,
        "students": {"total": total_students, "paid_ever": paid_ever, "active_now": active_users, "never_paid": max(0, total_students - paid_ever),
                     "conversion_percent": conversion, "expiring_within_7_days": expiring_7d},
        "revenue_kes": {"total": revenue_total, "this_month": revenue_month, "last_30_days": revenue_30d},
        "payments_by_status": by_status, "by_plan": by_plan, "monthly": monthly,
    }), 200


def _filtered():
    status = (request.args.get("status") or "").strip().lower()
    term = (request.args.get("q") or "").strip()[:100]
    query = (db.session.query(Payment, User, SubscriptionPlan.name)
             .join(User, User.id == Payment.user_id)
             .outerjoin(Subscription, Subscription.id == Payment.subscription_id)
             .outerjoin(SubscriptionPlan, SubscriptionPlan.id == Subscription.plan_id))
    if status in STATUSES:
        query = query.filter(Payment.status == status)
    if term:
        like = f"%{term.replace('%', '').replace('_', '')}%"
        query = query.filter(db.or_(User.name.ilike(like), User.email.ilike(like), Payment.mpesa_receipt.ilike(like), Payment.phone_number.ilike(like)))
    return query.order_by(Payment.created_at.desc())


def _row(payment, user, plan):
    return {"id": payment.id, "student": user.name, "email": user.email, "plan": plan, "amount_kes": _money(payment.amount_kes),
            "phone": payment.phone_number, "receipt": payment.mpesa_receipt, "status": payment.status,
            "note": payment.result_description, "date": payment.created_at.isoformat() if payment.created_at else None}


@payment_reports_bp.get("")
@superadmin_required
def list_payments():
    page = max(1, request.args.get("page", 1, type=int) or 1)
    per = min(100, max(1, request.args.get("per_page", 25, type=int) or 25))
    query = _filtered()
    total = query.count()
    rows = query.limit(per).offset((page - 1) * per).all()
    return jsonify({"payments": [_row(*r) for r in rows], "total": total, "page": page, "per_page": per}), 200


def _safe_cell(value):
    # A spreadsheet runs text that starts with = + - @ as a formula, and names/emails are typed by users.
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


@payment_reports_bp.get("/export.csv")
@superadmin_required
def export_csv():
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["Date", "Student", "Email", "Plan", "Amount (KES)", "Phone", "M-Pesa receipt", "Status", "Note"])
    for payment, user, plan in _filtered().limit(20000).all():
        r = _row(payment, user, plan)
        writer.writerow([_safe_cell(x) for x in (r["date"], r["student"], r["email"], r["plan"], r["amount_kes"], r["phone"], r["receipt"], r["status"], r["note"])])
    log_action(g.current_user, "payments_exported", "payment", None, "Exported payment report")
    return Response(out.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=studypulse-payments.csv", "Cache-Control": "no-store"})

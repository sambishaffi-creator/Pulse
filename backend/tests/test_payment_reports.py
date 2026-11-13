"""The Super Administrator's payment summary, list and CSV export."""
import datetime as dt

from app.models import Payment, Role, Subscription, SubscriptionPlan
from app.utils.time_utils import utcnow
from tests.conftest import auth_headers, make_user


def _world(db):
    plan = SubscriptionPlan(name="Premium Monthly", price_kes=500, duration_days=30)
    db.session.add(plan); db.session.commit()
    people = [make_user(db, f"s{i}@x.co", "Passw0rd1234", Role.STUDENT) for i in range(4)]
    now = utcnow()
    def pay(user, status, amount=500, receipt=None, ago=dt.timedelta(days=1), name=None):
        sub = Subscription(user_id=user.id, plan_id=plan.id, status="active" if status == "success" else "pending",
                           starts_at=now - ago, expires_at=now + dt.timedelta(days=5) if status == "success" else None)
        db.session.add(sub); db.session.flush()
        p = Payment(user_id=user.id, subscription_id=sub.id, amount_kes=amount, phone_number="254700000001", status=status, mpesa_receipt=receipt)
        p.created_at = now - ago
        db.session.add(p)
    pay(people[0], "success", receipt="RCP1")
    pay(people[0], "success", receipt="RCP2", ago=dt.timedelta(days=40))     # same student paid twice
    pay(people[1], "success", receipt="RCP3")
    pay(people[2], "failed"); pay(people[3], "review")
    db.session.commit()
    return people


def test_summary_counts_students_and_money_correctly(client, db, superadmin_user):
    _world(db)
    data = client.get("/api/superadmin/payments/summary", headers=auth_headers(superadmin_user)).get_json()
    assert data["students"]["total"] == 4 and data["students"]["paid_ever"] == 2     # two people, three successful payments
    assert data["students"]["never_paid"] == 2 and data["students"]["conversion_percent"] == 50.0
    assert data["students"]["active_now"] == 2 and data["students"]["expiring_within_7_days"] == 2
    assert data["revenue_kes"]["total"] == 1500 and data["revenue_kes"]["last_30_days"] == 1000
    assert data["payments_by_status"]["review"] == 1 and data["payments_by_status"]["failed"] == 1
    assert "2 of 4 students have paid" in data["statement"] and "1 payment(s) need your review" in data["statement"]
    assert data["by_plan"][0]["plan"] == "Premium Monthly" and len(data["monthly"]) == 6


def test_list_filters_by_status_and_search(client, db, superadmin_user):
    _world(db); h = auth_headers(superadmin_user)
    assert client.get("/api/superadmin/payments?status=review", headers=h).get_json()["total"] == 1
    assert client.get("/api/superadmin/payments?q=RCP3", headers=h).get_json()["payments"][0]["email"] == "s1@x.co"
    assert client.get("/api/superadmin/payments?q=%25", headers=h).status_code == 200      # a lone % cannot match everything / break the query


def test_csv_export_neutralises_spreadsheet_formulas(client, db, superadmin_user):
    people = _world(db)
    people[2].name = '=HYPERLINK("http://evil","click")'; db.session.commit()
    res = client.get("/api/superadmin/payments/export.csv", headers=auth_headers(superadmin_user))
    assert res.status_code == 200 and res.mimetype == "text/csv"
    text = res.get_data(as_text=True)
    assert "'=HYPERLINK" in text and ",=HYPERLINK" not in text and text.splitlines()[0].startswith("Date,Student")


def test_only_the_super_administrator_can_see_payments(client, db, student_user, admin_user):
    for who in (student_user, admin_user):
        for url in ("/api/superadmin/payments/summary", "/api/superadmin/payments", "/api/superadmin/payments/export.csv"):
            assert client.get(url, headers=auth_headers(who)).status_code == 403
    assert client.get("/api/superadmin/payments/summary").status_code == 401

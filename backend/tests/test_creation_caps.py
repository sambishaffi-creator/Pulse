"""One student must not be able to create unlimited records."""
import datetime as dt
import pytest
from app.extensions import db
from app.models import User, Role, Subscription, SubscriptionPlan
from app.utils.auth_utils import hash_password
from app.utils.time_utils import local_today


@pytest.fixture()
def student(app):
    from app.extensions import limiter
    limiter.enabled = False            # these tests are about the per-user caps, not request rate limits
    yield _make_student(app)
    limiter.enabled = True


def _make_student(app):
    plan = SubscriptionPlan(name="P", price_kes=1, duration_days=30, is_active=True); db.session.add(plan)
    u = User(name="Capper", email="cap@t.io", password_hash=hash_password("Passw0rd1"), role=Role.STUDENT, email_verified=True)
    db.session.add(u); db.session.flush()
    db.session.add(Subscription(user_id=u.id, plan_id=plan.id, status="active", starts_at=dt.datetime.utcnow(), expires_at=dt.datetime.utcnow() + dt.timedelta(days=30)))
    db.session.commit()
    c = app.test_client(); assert c.post("/api/auth/login", json={"email": "cap@t.io", "password": "Passw0rd1"}).status_code == 200
    return c


def post(c, url, body):
    return c.post(url, json=body, headers={"X-CSRF-Token": c.get_cookie("sp_csrf").value})


def fill(c, make, limit, url):
    codes = [post(c, url, make(i)).status_code for i in range(limit + 3)]
    assert set(codes[:limit]) <= {200, 201}, codes[:limit][:5]
    assert all(code == 400 for code in codes[limit:]), codes[limit:]


def test_semester_cap(app, student):
    t = local_today()
    fill(student, lambda i: {"semester_name": f"S{i}", "start_date": str(t), "end_date": str(t + dt.timedelta(days=60))}, 30, "/api/semesters")


def test_goal_and_portfolio_caps(app, student):
    fill(student, lambda i: {"title": f"G{i}"}, 100, "/api/intelligence/goals")
    fill(student, lambda i: {"title": f"P{i}", "item_type": "project"}, 200, "/api/intelligence/portfolio")


def test_availability_window_cap(app, student):
    fill(student, lambda i: {"day_of_week": i % 7, "start_time": "09:00", "end_time": "10:00"}, 100, "/api/availability/windows")


def test_assignment_analysis_cap(app, student):
    fill(student, lambda i: {"text": f"Write an essay number {i} about cells"}, 100, "/api/intelligence/assignments/analyze")

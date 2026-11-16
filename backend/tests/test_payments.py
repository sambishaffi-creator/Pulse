"""Payment flow: STK start, Safaricom callback, reconciliation, renewal."""
import datetime as dt
import pytest

from app.extensions import db
from app.models import Payment, Subscription, SubscriptionPlan, User, Role
from app.utils.auth_utils import hash_password
from app.utils.time_utils import utcnow

SECRET = "test-callback-secret-0123456789"


@pytest.fixture()
def setup(app):
    app.config["DARAJA_CALLBACK_SECRET"] = SECRET
    app.config["DARAJA_CALLBACK_ALLOWED_IPS"] = ""
    user = User(name="Payer", email="payer@t.io", password_hash=hash_password("Passw0rd1"), role=Role.STUDENT, email_verified=True)
    admin = User(name="Adm", email="padm@t.io", password_hash=hash_password("Passw0rd1"), role=Role.ADMIN, email_verified=True)
    plan = SubscriptionPlan(name="Monthly", price_kes=500, duration_days=30, is_active=True)
    db.session.add_all([user, admin, plan])
    db.session.commit()
    return {"user": user.id, "plan": plan.id, "admin": admin.id}


def make_payment(setup, phone="254712345678", checkout="ws_CO_1", amount=500, created_ago=None, status="pending"):
    sub = Subscription(user_id=setup["user"], plan_id=setup["plan"], status="pending")
    db.session.add(sub)
    db.session.flush()
    pay = Payment(user_id=setup["user"], subscription_id=sub.id, amount_kes=amount, phone_number=phone,
                  status=status, checkout_request_id=checkout)
    if created_ago:
        pay.created_at = utcnow() - created_ago
    db.session.add(pay)
    db.session.commit()
    return pay.id, sub.id


def body(checkout="ws_CO_1", code=0, amount=500, phone=254712345678, desc="ok"):
    items = [{"Name": "Amount", "Value": amount}, {"Name": "MpesaReceiptNumber", "Value": "RCP123"},
             {"Name": "PhoneNumber", "Value": phone}]
    cb = {"MerchantRequestID": "m1", "CheckoutRequestID": checkout, "ResultCode": code, "ResultDesc": desc}
    if code == 0:
        cb["CallbackMetadata"] = {"Item": items}
    return {"Body": {"stkCallback": cb}}


def post_cb(client, payload, secret=SECRET):
    return client.post(f"/api/payments/callback/{secret}", json=payload)


def test_success_callback_activates_subscription(app, client, setup):
    pid, sid = make_payment(setup)
    assert post_cb(client, body()).status_code == 200
    pay, sub = db.session.get(Payment, pid), db.session.get(Subscription, sid)
    assert pay.status == "success" and pay.mpesa_receipt == "RCP123"
    assert sub.status == "active" and sub.expires_at > utcnow() + dt.timedelta(days=29)


def test_wrong_secret_rejected_and_nothing_changes(app, client, setup):
    pid, _ = make_payment(setup)
    assert post_cb(client, body(), secret="nope").status_code == 403
    assert db.session.get(Payment, pid).status == "pending"


def test_replay_is_idempotent(app, client, setup):
    pid, sid = make_payment(setup)
    post_cb(client, body())
    first_expiry = db.session.get(Subscription, sid).expires_at
    assert post_cb(client, body()).status_code == 200
    assert db.session.get(Subscription, sid).expires_at == first_expiry


def test_unknown_checkout_is_acknowledged_without_effect(app, client, setup):
    assert post_cb(client, body(checkout="never-seen")).status_code == 200
    assert Payment.query.count() == 0


@pytest.mark.parametrize("stored", ["0712345678", "712345678", "+254712345678", "254712345678"])
def test_phone_formats_all_verify(app, client, setup, stored):
    pid, _ = make_payment(setup, phone=stored)
    post_cb(client, body())
    assert db.session.get(Payment, pid).status == "success"


def test_masked_phone_does_not_block_success(app, client, setup):
    pid, _ = make_payment(setup)
    post_cb(client, body(phone="254712***678"))
    assert db.session.get(Payment, pid).status == "success"


def test_amount_mismatch_goes_to_review_not_failed(app, client, setup):
    pid, sid = make_payment(setup)
    post_cb(client, body(amount=1))
    assert db.session.get(Payment, pid).status == "review"
    assert db.session.get(Subscription, sid).status == "pending"
    from app.models import Notification
    assert Notification.query.filter_by(user_id=setup["admin"]).count() >= 1


def test_phone_mismatch_goes_to_review(app, client, setup):
    pid, _ = make_payment(setup)
    post_cb(client, body(phone=254799999999))
    assert db.session.get(Payment, pid).status == "review"


def test_failed_callback_cancels_subscription(app, client, setup):
    pid, sid = make_payment(setup)
    post_cb(client, body(code=1032, desc="Request cancelled by user"))
    assert db.session.get(Payment, pid).status == "failed"
    assert db.session.get(Subscription, sid).status == "cancelled"


def test_late_success_after_timeout_is_still_honoured(app, client, setup):
    pid, sid = make_payment(setup, status="failed")
    post_cb(client, body())
    assert db.session.get(Payment, pid).status == "success"
    assert db.session.get(Subscription, sid).status == "active"


def test_failure_after_success_cannot_undo_it(app, client, setup):
    pid, _ = make_payment(setup)
    post_cb(client, body())
    post_cb(client, body(code=1, desc="late noise"))
    assert db.session.get(Payment, pid).status == "success"


def test_ip_allow_list_enforced_when_configured(app, client, setup):
    app.config["DARAJA_CALLBACK_ALLOWED_IPS"] = "196.201.214.200, 196.201.214.206"
    pid, _ = make_payment(setup)
    assert post_cb(client, body()).status_code == 403          # test client is 127.0.0.1
    assert db.session.get(Payment, pid).status == "pending"
    app.config["DARAJA_CALLBACK_ALLOWED_IPS"] = "127.0.0.1"
    assert post_cb(client, body()).status_code == 200
    assert db.session.get(Payment, pid).status == "success"


def test_early_renewal_keeps_remaining_days(app, client, setup):
    existing = Subscription(user_id=setup["user"], plan_id=setup["plan"], status="active",
                            starts_at=utcnow(), expires_at=utcnow() + dt.timedelta(days=20))
    db.session.add(existing)
    db.session.commit()
    pid, sid = make_payment(setup, checkout="ws_CO_2")
    post_cb(client, body(checkout="ws_CO_2"))
    assert db.session.get(Subscription, sid).expires_at > utcnow() + dt.timedelta(days=49)


# ---- reconciliation ---------------------------------------------------------
def test_reconcile_confirms_payment_whose_callback_was_lost(app, setup, monkeypatch):
    from app.services import daraja_service, payment_service
    pid, sid = make_payment(setup, created_ago=dt.timedelta(minutes=10))
    monkeypatch.setattr(daraja_service, "query_transaction_status", lambda c: {"ResultCode": "0", "ResultDesc": "ok"})
    stats = payment_service.reconcile_pending_payments()
    assert stats["success"] == 1
    assert db.session.get(Payment, pid).status == "success"
    assert db.session.get(Subscription, sid).status == "active"


def test_reconcile_marks_cancelled_payment_failed(app, setup, monkeypatch):
    from app.services import daraja_service, payment_service
    pid, _ = make_payment(setup, created_ago=dt.timedelta(minutes=10))
    monkeypatch.setattr(daraja_service, "query_transaction_status", lambda c: {"ResultCode": "1032", "ResultDesc": "cancelled"})
    payment_service.reconcile_pending_payments()
    assert db.session.get(Payment, pid).status == "failed"


def test_reconcile_leaves_in_progress_and_errors_pending(app, setup, monkeypatch):
    from app.services import daraja_service, payment_service
    pid, _ = make_payment(setup, created_ago=dt.timedelta(minutes=10))
    monkeypatch.setattr(daraja_service, "query_transaction_status", lambda c: {"errorCode": "500.001.1001", "errorMessage": "being processed"})
    assert payment_service.reconcile_pending_payments()["still_pending"] == 1
    def boom(c): raise RuntimeError("network down")
    monkeypatch.setattr(daraja_service, "query_transaction_status", boom)
    assert payment_service.reconcile_pending_payments()["errors"] == 1
    assert db.session.get(Payment, pid).status == "pending"


def test_reconcile_skips_fresh_payments(app, setup, monkeypatch):
    from app.services import daraja_service, payment_service
    make_payment(setup, created_ago=dt.timedelta(seconds=30))
    monkeypatch.setattr(daraja_service, "query_transaction_status", lambda c: pytest.fail("should not be queried"))
    assert payment_service.reconcile_pending_payments()["checked"] == 0


def test_expire_stale_pending_closes_old_payments(app, setup):
    from app.services import payment_service
    pid, sid = make_payment(setup, created_ago=dt.timedelta(hours=30))
    payment_service.expire_stale_pending()
    assert db.session.get(Payment, pid).status == "failed"
    assert db.session.get(Subscription, sid).status == "cancelled"


# ---- starting a payment -----------------------------------------------------
def _login(app):
    c = app.test_client()
    assert c.post("/api/auth/login", json={"email": "payer@t.io", "password": "Passw0rd1"}).status_code == 200
    return c


def _csrf(c):
    return {"X-CSRF-Token": c.get_cookie("sp_csrf").value}


def test_stk_push_stores_normalised_phone_and_blocks_double_submit(app, setup, monkeypatch):
    from app.routes import payments
    monkeypatch.setattr(payments, "initiate_stk_push", lambda **kw: {"MerchantRequestID": "m", "CheckoutRequestID": "ws_X"})
    c = _login(app)
    r = c.post("/api/payments/stkpush", json={"plan_id": setup["plan"], "phone_number": "0712345678"}, headers=_csrf(c))
    assert r.status_code == 202
    assert Payment.query.first().phone_number == "254712345678"
    r2 = c.post("/api/payments/stkpush", json={"plan_id": setup["plan"], "phone_number": "0712345678"}, headers=_csrf(c))
    assert r2.status_code == 429


# ---- scheduled session reminders -----------------------------------------------
def test_scheduled_job_flags_missed_and_sends_reminders(app, setup):
    from app.models import ScheduleEntry, Semester, Unit, Topic, Notification
    from app.utils.time_utils import local_now
    from app.services.session_reminders import process_all_pending
    now_d = local_now().date()
    sem = Semester(user_id=setup["user"], semester_name="S", start_date=local_now().date(), end_date=local_now().date() + dt.timedelta(days=30))
    db.session.add(sem); db.session.flush()
    unit = Unit(semester_id=sem.id, unit_name="U", difficulty_level="Medium", exam_date=now_d + dt.timedelta(days=10)); db.session.add(unit); db.session.flush()
    topic = Topic(unit_id=unit.id, topic_name="Topic A"); db.session.add(topic); db.session.flush()
    now = local_now()
    past = ScheduleEntry(user_id=setup["user"], topic_id=topic.id, scheduled_date=now.date(), duration_minutes=30,
                         scheduled_start_time=(now - dt.timedelta(hours=2)).time(), status="Pending")
    soon = ScheduleEntry(user_id=setup["user"], topic_id=topic.id, scheduled_date=now.date(), duration_minutes=30,
                         scheduled_start_time=(now + dt.timedelta(minutes=10)).time(), status="Pending")
    db.session.add_all([past, soon]); db.session.commit()
    if now.hour >= 22 or now.hour < 2:
        pytest.skip("clock too close to midnight for same-day arithmetic")
    stats = process_all_pending()
    assert stats["missed"] == 1 and stats["reminded"] == 1
    kinds = {n.type for n in Notification.query.filter_by(user_id=setup["user"]).all()}
    assert {"session_missed", "session_reminder"} <= kinds
    db.session.refresh(past)
    assert past.status == "Missed"                                                   # the status really changes now
    again = process_all_pending()
    assert again["missed"] == 0 and again["reminded"] == 0                          # never notifies twice


def test_allow_list_accepts_cidr_ranges_and_ignores_malformed_entries(app):
    from app.routes.payments import _ip_allowed
    allowed = ["196.201.214.0/24", "196.201.212.127", "not-an-ip", "300.1.1.1/8"]
    assert _ip_allowed("196.201.214.77", allowed) and _ip_allowed("196.201.212.127", allowed)
    assert not _ip_allowed("196.201.215.1", allowed) and not _ip_allowed("garbage", allowed) and not _ip_allowed("", allowed)
    assert not _ip_allowed("10.0.0.1", [])


@pytest.mark.parametrize("configured,expected", [
    ("https://app.example.com/api/payments/callback", "https://app.example.com/api/payments/callback/SECRET123"),
    ("https://app.example.com/api/payments/callback/", "https://app.example.com/api/payments/callback/SECRET123"),
    ("https://app.example.com/api/payments/callback/SECRET123", "https://app.example.com/api/payments/callback/SECRET123"),
])
def test_callback_url_always_ends_with_the_secret_exactly_once(app, configured, expected):
    from app.services.daraja_service import callback_url
    app.config.update(DARAJA_CALLBACK_URL=configured, DARAJA_CALLBACK_SECRET="SECRET123")
    with app.app_context():
        assert callback_url() == expected


def test_callback_url_without_a_secret_is_left_alone(app):
    from app.services.daraja_service import callback_url
    app.config.update(DARAJA_CALLBACK_URL="https://x.example/api/payments/callback", DARAJA_CALLBACK_SECRET="")
    with app.app_context():
        assert callback_url() == "https://x.example/api/payments/callback"


def _bare_success(checkout="ws_CO_1"):
    # What a forger who knows the callback secret would send: "success", but no amount, phone or receipt.
    return {"Body": {"stkCallback": {"MerchantRequestID": "m1", "CheckoutRequestID": checkout, "ResultCode": 0, "ResultDesc": "ok"}}}


def test_a_success_callback_without_payment_details_never_activates_a_subscription(app, client, setup):
    pid, sid = make_payment(setup)
    assert post_cb(client, _bare_success()).status_code == 200      # still acknowledged, so Safaricom does not retry
    pay, sub = db.session.get(Payment, pid), db.session.get(Subscription, sid)
    assert pay.status == "review" and sub.status != "active"        # parked for a human, nothing granted


def test_a_success_callback_without_a_receipt_is_parked_too(app, client, setup):
    pid, sid = make_payment(setup)
    payload = body()
    payload["Body"]["stkCallback"]["CallbackMetadata"]["Item"] = [{"Name": "Amount", "Value": 500}, {"Name": "PhoneNumber", "Value": 254712345678}]
    post_cb(client, payload)
    assert db.session.get(Payment, pid).status == "review" and db.session.get(Subscription, sid).status != "active"


def test_the_reconciler_still_confirms_payments_without_callback_details(app, setup, monkeypatch):
    # Safaricom's status query carries no metadata by design, so the strictness applies to the callback only.
    from app.services import payment_service as ps, daraja_service as ds
    pid, sid = make_payment(setup, created_ago=dt.timedelta(minutes=10))
    monkeypatch.setattr(ds, "query_transaction_status", lambda checkout: {"ResultCode": "0", "ResultDesc": "ok"})
    ps.reconcile_pending_payments()
    assert db.session.get(Payment, pid).status == "success" and db.session.get(Subscription, sid).status == "active"


# ---- Safaricom confirms before a callback activates anything ----------------------------------------------

def _confirm_on(app):
    app.config.update(DARAJA_CONFIRM_CALLBACKS=True, DARAJA_CONSUMER_KEY="key")


def test_a_forged_callback_with_perfect_details_still_grants_nothing_when_safaricom_disagrees(app, client, setup, monkeypatch):
    from app.services import daraja_service as ds
    _confirm_on(app)
    monkeypatch.setattr(ds, "query_transaction_status", lambda checkout, timeout=15: {"ResultCode": "1032", "ResultDesc": "cancelled"})
    pid, sid = make_payment(setup)
    assert post_cb(client, body()).status_code == 200                # a leaked secret + a well-formed forgery
    assert db.session.get(Payment, pid).status == "pending" and db.session.get(Subscription, sid).status != "active"


def test_a_callback_safaricom_confirms_activates_as_before(app, client, setup, monkeypatch):
    from app.services import daraja_service as ds
    _confirm_on(app)
    monkeypatch.setattr(ds, "query_transaction_status", lambda checkout, timeout=15: {"ResultCode": "0", "ResultDesc": "ok"})
    pid, sid = make_payment(setup)
    post_cb(client, body())
    assert db.session.get(Payment, pid).status == "success" and db.session.get(Subscription, sid).status == "active"


def test_when_safaricom_does_not_answer_the_payment_waits_and_the_reconciler_finishes_it(app, client, setup, monkeypatch):
    from app.services import daraja_service as ds, payment_service as ps
    _confirm_on(app)
    def down(checkout, timeout=15): raise ds.DarajaError("timeout")
    monkeypatch.setattr(ds, "query_transaction_status", down)
    pid, sid = make_payment(setup, created_ago=dt.timedelta(minutes=10))
    assert post_cb(client, body()).status_code == 200                # acknowledged, so Safaricom does not keep retrying
    assert db.session.get(Payment, pid).status == "pending"
    monkeypatch.setattr(ds, "query_transaction_status", lambda checkout, timeout=15: {"ResultCode": "0", "ResultDesc": "ok"})
    ps.reconcile_pending_payments()
    assert db.session.get(Payment, pid).status == "success" and db.session.get(Subscription, sid).status == "active"

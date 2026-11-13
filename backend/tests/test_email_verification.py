import hashlib
from datetime import datetime, timedelta
from app.utils.time_utils import utcnow

from app.models import User, EmailVerificationChallenge, Role
from app.utils.auth_utils import hash_password


def test_registration_requires_email_verification(client, db, monkeypatch):
    monkeypatch.setattr("app.routes.auth.send_verification_otp", lambda user, otp, challenge_id: True)
    resp = client.post("/api/auth/register", json={
        "name": "New Student", "email": "newstudent@example.com", "password": "Passw0rd123",
    })
    assert resp.status_code == 201
    payload = resp.get_json()
    assert payload["verification_required"] is True
    user = User.query.filter_by(email="newstudent@example.com").first()
    assert user is not None and user.email_verified is False
    assert EmailVerificationChallenge.query.filter_by(user_id=user.id).count() == 1


def test_unverified_user_cannot_login(client, db):
    user = User(name="Unverified", email="unverified@example.com", password_hash=hash_password("Passw0rd"), role=Role.STUDENT)
    db.session.add(user); db.session.commit()
    resp = client.post("/api/auth/login", json={"email": user.email, "password": "Passw0rd"})
    assert resp.status_code == 403
    assert resp.get_json()["email_verification_required"] is True


def test_verification_otp_is_single_use_and_hashed(client, db, monkeypatch):
    user = User(name="Pending", email="pending@example.com", password_hash=hash_password("Passw0rd"), role=Role.STUDENT)
    db.session.add(user); db.session.commit()
    otp = "123456"
    challenge = EmailVerificationChallenge(
        user_id=user.id,
        otp_hash=hashlib.sha256(otp.encode()).hexdigest(),
        expires_at=utcnow() + timedelta(minutes=10),
    )
    db.session.add(challenge); db.session.commit()
    monkeypatch.setattr("app.routes.auth.send_verification_confirmation", lambda user: None)

    first = client.post("/api/auth/verify-email", json={"email": user.email, "otp": otp})
    assert first.status_code == 200
    assert db.session.get(User, user.id).email_verified is True

    second = client.post("/api/auth/verify-email", json={"email": user.email, "otp": otp})
    assert second.status_code == 200
    assert second.get_json()["verified"] is True
    assert challenge.consumed_at is not None


def test_wrong_otp_is_counted_and_never_returned(client, db):
    user = User(name="Pending", email="wrong@example.com", password_hash=hash_password("Passw0rd"), role=Role.STUDENT)
    db.session.add(user); db.session.commit()
    challenge = EmailVerificationChallenge(
        user_id=user.id,
        otp_hash=hashlib.sha256(b"123456").hexdigest(),
        expires_at=utcnow() + timedelta(minutes=10),
    )
    db.session.add(challenge); db.session.commit()
    resp = client.post("/api/auth/verify-email", json={"email": user.email, "otp": "000000"})
    assert resp.status_code == 400
    assert "otp" not in str(resp.get_json()).lower()
    assert challenge.attempts == 1


def test_resend_reports_the_same_cooldown_for_every_address(client, db):
    # The page shows a countdown from this value. It must be identical for unknown and known accounts,
    # so the response still reveals nothing about which addresses are registered.
    unknown = client.post("/api/auth/resend-verification", json={"email": "nobody@example.com"})
    known_user = User(name="Known", email="known@example.com", password_hash=hash_password("Passw0rd1234"), role=Role.STUDENT, email_verified=False)
    db.session.add(known_user); db.session.commit()
    known = client.post("/api/auth/resend-verification", json={"email": "known@example.com"})
    assert unknown.status_code == known.status_code == 200
    assert unknown.get_json() == known.get_json()
    assert unknown.get_json()["retry_after"] >= 1

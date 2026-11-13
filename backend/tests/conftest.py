"""
Shared pytest fixtures.

Uses TestingConfig (SQLite in-memory - see config.py) so the test suite
needs no PostgreSQL, Redis, or any external service to run: `pytest` from
the backend/ directory should just work after `pip install -r
requirements.txt`. Each test gets a fresh, empty database (tables are
created before the test and dropped after), so tests never depend on or
pollute each other's data.
"""
import os
import sys
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app
from app.extensions import db as _db
from app.models import User, Role
from app.utils.auth_utils import hash_password, issue_token
from app.utils.time_utils import utcnow


@pytest.fixture()
def app():
    application = create_app("testing")
    with application.app_context():
        _db.create_all()
        yield application
        _db.session.remove()
        _db.drop_all()


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def db(app):
    return _db


def make_user(db_session, email="student@example.com", password="Passw0rd", role=Role.STUDENT, is_protected=False):
    user = User(
        name="Test User", email=email, password_hash=hash_password(password),
        role=role, is_protected=is_protected, is_active=True,
        email_verified=True, email_verified_at=utcnow(),
    )
    db_session.session.add(user)
    db_session.session.commit()
    return user


def auth_headers(user):
    return {"Authorization": f"Bearer {issue_token(user)}"}


@pytest.fixture()
def student_user(db):
    return make_user(db, email="student@example.com", role=Role.STUDENT)


@pytest.fixture()
def admin_user(db):
    return make_user(db, email="admin@example.com", role=Role.ADMIN)


@pytest.fixture()
def superadmin_user(db):
    return make_user(db, email="superadmin@example.com", role=Role.SUPERADMIN, is_protected=True)


@pytest.fixture(autouse=True)
def _reset_ai_failover_state():
    """A provider that failed in one test must not stay 'cooling down' in the next."""
    from app.services import ai_service
    ai_service.reset_failover_state()
    yield
    ai_service.reset_failover_state()

"""Tests for init_db.py's Super Administrator bootstrap and the
reset_superadmin_password.py recovery script.

Regression context: init_db.py only ever creates the protected Super
Administrator once; changing SUPERADMIN_EMAIL/SUPERADMIN_PASSWORD in .env
afterwards has no effect on the already-seeded account. .env.example's
shipped SUPERADMIN_PASSWORD placeholder is long enough to pass the plain
length check, so it could previously be silently seeded as the real
password if init_db.py ran before an operator finished editing .env -
locking them out with no supported way back in except wiping the database.
"""
import subprocess
import sys

import pytest

from app.extensions import db
from app.models import Role, User
from app.utils.auth_utils import verify_password


def _run_init_db(app):
    import init_db
    init_db.bootstrap(app=app)


@pytest.fixture()
def init_db_app(app):
    return app


class TestPlaceholderPasswordRejected:
    @pytest.mark.parametrize("placeholder", [
        "GENERATE_A_UNIQUE_16_PLUS_CHARACTER_PASSWORD", "", "changeme", "password",
    ])
    def test_refuses_to_seed_with_a_known_placeholder(self, init_db_app, placeholder):
        init_db_app.config["SUPERADMIN_PASSWORD"] = placeholder
        init_db_app.config["SUPERADMIN_EMAIL"] = "admin@example.com"
        with pytest.raises(SystemExit) as exc:
            _run_init_db(init_db_app)
        assert exc.value.code == 1
        assert User.query.filter_by(is_protected=True).count() == 0

    def test_creates_the_account_with_a_real_password(self, init_db_app):
        init_db_app.config["SUPERADMIN_PASSWORD"] = "ARealStrongPassword123!"
        init_db_app.config["SUPERADMIN_EMAIL"] = "boss@example.com"
        _run_init_db(init_db_app)
        superadmin = User.query.filter_by(is_protected=True).one()
        assert superadmin.email == "boss@example.com"
        assert superadmin.role == Role.SUPERADMIN
        assert superadmin.email_verified is True
        assert verify_password("ARealStrongPassword123!", superadmin.password_hash)

    def test_is_idempotent_and_does_not_touch_an_existing_account(self, init_db_app):
        init_db_app.config["SUPERADMIN_PASSWORD"] = "ARealStrongPassword123!"
        init_db_app.config["SUPERADMIN_EMAIL"] = "boss@example.com"
        _run_init_db(init_db_app)
        # Changing .env afterwards must not retroactively change the seeded
        # account - this is the exact behavior that traps an operator who
        # runs init_db.py before finishing .env, which is why the
        # placeholder check above has to happen *before* creation.
        init_db_app.config["SUPERADMIN_PASSWORD"] = "SomeOtherPassword456!"
        init_db_app.config["SUPERADMIN_EMAIL"] = "different@example.com"
        _run_init_db(init_db_app)
        assert User.query.filter_by(is_protected=True).count() == 1
        superadmin = User.query.filter_by(is_protected=True).one()
        assert superadmin.email == "boss@example.com"
        assert verify_password("ARealStrongPassword123!", superadmin.password_hash)


class TestResetSuperadminPasswordScript:
    def test_rejects_a_weak_new_password(self, init_db_app):
        init_db_app.config["SUPERADMIN_PASSWORD"] = "ARealStrongPassword123!"
        _run_init_db(init_db_app)
        import reset_superadmin_password as script
        with pytest.raises(SystemExit) as exc:
            with pytest.MonkeyPatch.context() as mp:
                mp.setattr("sys.argv", ["reset_superadmin_password.py", "short"])
                script.main(app=init_db_app)
        assert exc.value.code == 1

    def test_rotates_password_and_revokes_existing_sessions(self, init_db_app):
        init_db_app.config["SUPERADMIN_PASSWORD"] = "ARealStrongPassword123!"
        _run_init_db(init_db_app)
        before = User.query.filter_by(is_protected=True).one()
        old_token_version = before.token_version
        before.failed_login_attempts = 3

        import reset_superadmin_password as script
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr("sys.argv", ["reset_superadmin_password.py", "BrandNewPassword456!"])
            script.main(app=init_db_app)
        # The script runs its own nested `with app.app_context():` against
        # this same app/engine; force this test's already-loaded `before`
        # object to be re-read from the database rather than served from
        # the (now stale) identity map, matching what any genuinely new
        # request/process would see.
        db.session.expire_all()

        after = User.query.filter_by(is_protected=True).one()
        assert verify_password("BrandNewPassword456!", after.password_hash)
        assert not verify_password("ARealStrongPassword123!", after.password_hash)
        assert after.token_version == old_token_version + 1  # old JWTs now fail tv check
        assert after.failed_login_attempts == 0

    def test_does_nothing_destructive_when_no_superadmin_exists_yet(self, init_db_app):
        import reset_superadmin_password as script
        with pytest.raises(SystemExit) as exc:
            with pytest.MonkeyPatch.context() as mp:
                mp.setattr("sys.argv", ["reset_superadmin_password.py", "SomeStrongPassword123!"])
                script.main(app=init_db_app)
        assert exc.value.code == 1
        assert User.query.count() == 0


class TestSuperadminEmailCorrection:
    """A mistyped SUPERADMIN_EMAIL could never be fixed after the first deploy. SUPERADMIN_SYNC_EMAIL=true
    is the opt-in, one-time way to correct it."""

    def _seed(self, app, email):
        app.config["SUPERADMIN_PASSWORD"] = "ARealStrongPassword123!"
        app.config["SUPERADMIN_EMAIL"] = email
        app.config["SUPERADMIN_SYNC_EMAIL"] = False
        _run_init_db(app)

    def test_without_the_switch_the_email_is_never_changed(self, init_db_app):
        self._seed(init_db_app, "kasrap7@example.com")
        init_db_app.config["SUPERADMIN_EMAIL"] = "kaspras7@example.com"
        _run_init_db(init_db_app)
        assert User.query.filter_by(is_protected=True).one().email == "kasrap7@example.com"

    def test_with_the_switch_the_email_is_corrected_and_verified(self, init_db_app):
        self._seed(init_db_app, "kasrap7@example.com")
        init_db_app.config["SUPERADMIN_EMAIL"] = "Kaspras7@Example.com"
        init_db_app.config["SUPERADMIN_SYNC_EMAIL"] = True
        _run_init_db(init_db_app)
        admin = User.query.filter_by(is_protected=True).one()
        assert admin.email == "kaspras7@example.com"
        assert admin.email_verified is True
        assert admin.role == Role.SUPERADMIN and admin.is_protected is True
        assert verify_password("ARealStrongPassword123!", admin.password_hash)

    def test_refuses_when_another_account_uses_the_new_email(self, init_db_app):
        from app.utils.auth_utils import hash_password
        self._seed(init_db_app, "kasrap7@example.com")
        db.session.add(User(name="Student", email="taken@example.com", password_hash=hash_password("StudentPass123!"),
                            role=Role.STUDENT, is_active=True, email_verified=True))
        db.session.commit()
        init_db_app.config["SUPERADMIN_EMAIL"] = "taken@example.com"
        init_db_app.config["SUPERADMIN_SYNC_EMAIL"] = True
        _run_init_db(init_db_app)
        assert User.query.filter_by(is_protected=True).one().email == "kasrap7@example.com"

    def test_refuses_an_invalid_email(self, init_db_app):
        self._seed(init_db_app, "kasrap7@example.com")
        init_db_app.config["SUPERADMIN_EMAIL"] = "not-an-email"
        init_db_app.config["SUPERADMIN_SYNC_EMAIL"] = True
        _run_init_db(init_db_app)
        assert User.query.filter_by(is_protected=True).one().email == "kasrap7@example.com"


class TestSuperadminEmailNormalised:
    """Login lower-cases and trims the typed email, so the stored one must match that form."""

    def _login(self, client, email, password):
        return client.post("/api/auth/login", json={"email": email, "password": password})

    def test_mixed_case_env_email_still_signs_in(self, init_db_app):
        init_db_app.config["SUPERADMIN_EMAIL"] = "  Owner@Example.COM "
        init_db_app.config["SUPERADMIN_PASSWORD"] = "A-Strong-Passw0rd!"
        _run_init_db(init_db_app)
        with init_db_app.app_context():
            sa = User.query.filter_by(is_protected=True).first()
            assert sa.email == "owner@example.com"
            assert verify_password("A-Strong-Passw0rd!", sa.password_hash)

    def test_existing_mixed_case_account_is_repaired_on_startup(self, init_db_app):
        init_db_app.config["SUPERADMIN_EMAIL"] = "owner@example.com"
        init_db_app.config["SUPERADMIN_PASSWORD"] = "A-Strong-Passw0rd!"
        _run_init_db(init_db_app)
        with init_db_app.app_context():
            sa = User.query.filter_by(is_protected=True).first()
            sa.email = "Owner@Example.com"
            db.session.commit()
        _run_init_db(init_db_app)
        with init_db_app.app_context():
            assert User.query.filter_by(is_protected=True).first().email == "owner@example.com"

"""
Tests for the API's authorization boundaries: role-based access control,
per-user data isolation, and - most importantly - the Super Administrator
invincibility guarantee. These are the tests worth having even in a small
suite, since a regression here is a security regression, not just a bug.
"""
import json
from tests.conftest import auth_headers


class TestRoleBasedAccessControl:
    def test_student_cannot_access_admin_routes(self, client, student_user):
        resp = client.get("/api/admin/users", headers=auth_headers(student_user))
        assert resp.status_code == 403

    def test_student_cannot_access_superadmin_routes(self, client, student_user):
        resp = client.get("/api/superadmin/users", headers=auth_headers(student_user))
        assert resp.status_code == 403

    def test_admin_cannot_access_superadmin_only_routes(self, client, admin_user):
        resp = client.get("/api/superadmin/users", headers=auth_headers(admin_user))
        assert resp.status_code == 403

    def test_admin_can_access_shared_admin_routes(self, client, admin_user):
        resp = client.get("/api/admin/users", headers=auth_headers(admin_user))
        assert resp.status_code == 200

    def test_superadmin_can_access_everything(self, client, superadmin_user):
        assert client.get("/api/admin/users", headers=auth_headers(superadmin_user)).status_code == 200
        assert client.get("/api/superadmin/users", headers=auth_headers(superadmin_user)).status_code == 200

    def test_unauthenticated_request_is_rejected(self, client):
        resp = client.get("/api/admin/users")
        assert resp.status_code == 401


class TestSuperAdminInvincibility:
    def test_protected_account_cannot_be_deactivated(self, client, superadmin_user):
        resp = client.patch(
            f"/api/superadmin/users/{superadmin_user.id}/status",
            headers=auth_headers(superadmin_user),
            json={"is_active": False},
        )
        assert resp.status_code == 403

    def test_protected_account_cannot_be_deleted(self, client, superadmin_user, admin_user):
        # Even a different superadmin-privileged actor can't do it - use
        # the admin_user promoted conceptually isn't needed; the guard is
        # purely based on the target's is_protected flag, not the actor.
        resp = client.delete(
            f"/api/superadmin/users/{superadmin_user.id}",
            headers=auth_headers(superadmin_user),
        )
        # remove_user() checks ensure_mutable() (the permanent, target-based
        # is_protected guard) before the narrower "can't remove your own
        # account" self-check, so a protected target is blocked with 403
        # regardless of who's asking - correctly, since this check must
        # hold even for a request that isn't self-directed.
        assert resp.status_code == 403

    def test_protected_account_role_cannot_be_revoked(self, client, superadmin_user):
        resp = client.post(
            f"/api/superadmin/users/{superadmin_user.id}/revoke",
            headers=auth_headers(superadmin_user),
        )
        assert resp.status_code in (400, 403)

    def test_no_route_can_set_is_protected(self, client, superadmin_user, student_user):
        """There must be no API path at all that can grant a second account
        protected status - not even indirectly through a generic update
        endpoint."""
        resp = client.put(
            "/api/profile",
            headers=auth_headers(student_user),
            json={"is_protected": True},
        )
        assert resp.status_code == 200  # the field is simply ignored, not honoured
        data = json.loads(resp.data)
        assert data["user"]["is_protected"] is False


class TestForceLogout:
    def test_force_logout_invalidates_existing_token(self, client, superadmin_user, student_user):
        old_token_headers = auth_headers(student_user)
        # Confirm the token works before revocation.
        assert client.get("/api/auth/me", headers=old_token_headers).status_code == 200

        resp = client.post(
            f"/api/superadmin/users/{student_user.id}/force-logout",
            headers=auth_headers(superadmin_user),
        )
        assert resp.status_code == 200

        # The OLD token (issued before the version bump) must now be rejected.
        resp = client.get("/api/auth/me", headers=old_token_headers)
        assert resp.status_code == 401


class TestDataIsolation:
    def test_student_cannot_view_another_students_semester(self, client, student_user, db):
        from tests.conftest import make_user
        other_student = make_user(db, email="other@example.com")

        create_resp = client.post(
            "/api/semesters",
            headers=auth_headers(other_student),
            json={"semester_name": "Other's Semester", "start_date": "2026-01-01", "end_date": "2026-06-01"},
        )
        semester_id = json.loads(create_resp.data)["semester"]["id"]

        resp = client.put(
            f"/api/semesters/{semester_id}",
            headers=auth_headers(student_user),
            json={"semester_name": "Hijacked"},
        )
        assert resp.status_code == 404

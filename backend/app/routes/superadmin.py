"""
Super Administrator routes.

The Super Administrator has full oversight of the entire system: every
student AND every regular Administrator. Only the Super Administrator can
appoint a new Administrator or revoke Administrator rights - a regular
Administrator cannot touch another Administrator's account (see
routes/admin.py, which is scoped to students only).

Every mutating action here passes through
`app.services.superadmin_guard.ensure_mutable`, which refuses to let ANY
route - including these - modify, deactivate, delete, or demote the single
protected Super Administrator account. There is deliberately no endpoint
anywhere in this codebase that sets `is_protected = True`; that flag is only
ever set once, directly in the database, by the `init_db.py` bootstrap
script at first deployment.
"""
from datetime import datetime
from app.utils.time_utils import utcnow
from flask import current_app, Blueprint, request, jsonify, g
from app.extensions import db
from app.models import User, Role, AuditLog, IPBan
from app.utils.auth_utils import superadmin_required
from app.utils.validators import is_valid_email, is_valid_password
from app.utils.auth_utils import hash_password
from app.services.superadmin_guard import ensure_mutable, ProtectedAccountError
from app.services.audit import log_action
from app.services.email_service import send_account_event
from app.services.mail_service import send_admin_appointment_email

superadmin_bp = Blueprint("superadmin", __name__, url_prefix="/api/superadmin")


@superadmin_bp.get("/users")
@superadmin_required
def list_all_users():
    """Full oversight: every user in the system, of every role.

    Capped at 2000 rows as a safety net against an unbounded full-table
    pull on a large deployment; see the matching note on admin.py's
    /admin/users for why this isn't true pagination yet.
    """
    users = User.query.order_by(User.created_at.desc()).limit(2000).all()
    return jsonify({"users": [u.to_dict() for u in users]}), 200


@superadmin_bp.post("/users/<int:user_id>/promote")
@superadmin_required
def promote_to_admin(user_id):
    target = db.session.get(User, user_id)
    if not target:
        return jsonify({"error": "User not found."}), 404
    try:
        ensure_mutable(target)
    except ProtectedAccountError as e:
        return jsonify({"error": str(e)}), 403

    if target.role == Role.SUPERADMIN:
        return jsonify({"error": "This user already has full administrative authority."}), 400

    target.role = Role.ADMIN
    db.session.commit()
    log_action(g.current_user, "appoint_admin", "user", target.id, f"{target.email} promoted to admin")
    send_admin_appointment_email(target.email, target.name)
    return jsonify({"message": f"{target.name} has been appointed as an Administrator.", "user": target.to_dict()}), 200


@superadmin_bp.post("/users/<int:user_id>/revoke")
@superadmin_required
def revoke_admin(user_id):
    target = db.session.get(User, user_id)
    if not target:
        return jsonify({"error": "User not found."}), 404
    try:
        ensure_mutable(target)
    except ProtectedAccountError as e:
        return jsonify({"error": str(e)}), 403

    if target.role != Role.ADMIN:
        return jsonify({"error": "This user does not currently hold Administrator rights."}), 400

    target.role = Role.STUDENT
    db.session.commit()
    log_action(g.current_user, "revoke_admin", "user", target.id, f"{target.email} demoted to student")
    return jsonify({"message": f"Administrator rights revoked for {target.name}.", "user": target.to_dict()}), 200


@superadmin_bp.patch("/users/<int:user_id>/status")
@superadmin_required
def toggle_any_status(user_id):
    target = db.session.get(User, user_id)
    if not target:
        return jsonify({"error": "User not found."}), 404
    try:
        ensure_mutable(target)
    except ProtectedAccountError as e:
        return jsonify({"error": str(e)}), 403

    data = request.get_json(silent=True) or {}
    target.is_active = bool(data.get("is_active", not target.is_active))
    db.session.commit()
    log_action(g.current_user, "toggle_user_status", "user", target.id, f"is_active={target.is_active}")
    return jsonify({"message": "Account status updated.", "user": target.to_dict()}), 200


@superadmin_bp.delete("/users/<int:user_id>")
@superadmin_required
def remove_user(user_id):
    target = db.session.get(User, user_id)
    if not target:
        return jsonify({"error": "User not found."}), 404
    try:
        ensure_mutable(target)
    except ProtectedAccountError as e:
        return jsonify({"error": str(e)}), 403

    if target.id == g.current_user.id:
        return jsonify({"error": "You cannot remove your own account."}), 400

    email = target.email
    mode = _erase_user(target)
    db.session.commit()
    log_action(g.current_user, "remove_user", "user", user_id, f"{mode} {email}")
    if mode == "anonymised":
        return jsonify({"message": f"User {email} has been removed. Payment records were retained for accounting, with personal details erased."}), 200
    return jsonify({"message": f"User {email} has been permanently removed."}), 200


def _erase_user(target):
    """Remove a user without tripping the (non-cascading) foreign keys.

    Personal study data is always deleted. Accounts that have payment records
    are anonymised in place instead of deleted so financial history stays
    intact; all others are hard-deleted.
    """
    from sqlalchemy import update, delete
    from app.models import (AuditLog, IPBan, Discount, Announcement, UserDiscount, AvailabilityWindow,
                            UnavailablePeriod, EmailOutbox, Payment, Subscription)
    uid = target.id
    # Records authored BY this user stay, but no longer point at them.
    db.session.execute(update(AuditLog).where(AuditLog.actor_id == uid).values(actor_id=None))
    db.session.execute(update(IPBan).where(IPBan.banned_by == uid).values(banned_by=None))
    db.session.execute(update(Discount).where(Discount.created_by == uid).values(created_by=None))
    db.session.execute(update(Announcement).where(Announcement.created_by == uid).values(created_by=None))
    db.session.execute(update(UserDiscount).where(UserDiscount.granted_by == uid).values(granted_by=None))
    # Personal data belonging to this user. Rows that own stored files are deleted
    # through the ORM so their files are removed after the commit (see file_cleanup).
    from app.models import IssueReport, ReportLog
    from app.services import avatar_service
    for semester in list(target.semesters):
        db.session.delete(semester)            # cascades to units, topics, uploads (and their files)
    for model in (IssueReport, ReportLog):
        for row in model.query.filter_by(user_id=uid).all():
            db.session.delete(row)
    if target.profile_picture and not str(target.profile_picture).startswith(("http://", "https://")):
        avatar_service.delete_avatar(current_app.config["AVATAR_FOLDER"], target.profile_picture)
    db.session.flush()
    # Everything else that points at this user (V13 evidence, learner state, goals,
    # reviews, groups, notifications, ...) is found from the schema itself, so a
    # table added later is covered without remembering to edit this function.
    users_table = User.__table__
    authored = {("audit_logs", "actor_id"), ("ip_bans", "banned_by"), ("discounts", "created_by"),
                ("announcements", "created_by"), ("user_discounts", "granted_by")}
    keep_tables = {"payments", "subscriptions"}      # financial records are retained
    for table in reversed(db.metadata.sorted_tables):
        if table is users_table or table.name in keep_tables:
            continue
        for column in table.columns:
            if any(fk.column.table is users_table for fk in column.foreign_keys) and (table.name, column.name) not in authored:
                db.session.execute(delete(table).where(column == uid))
    db.session.flush()

    if db.session.query(Payment.id).filter(Payment.user_id == uid).first():
        target.name = "Deleted user"
        target.email = f"deleted-{uid}@invalid.local"
        target.password_hash = "!"
        target.profile_picture = None
        target.is_active = False
        target.token_version = (target.token_version or 0) + 1
        return "anonymised"
    db.session.execute(delete(Subscription).where(Subscription.user_id == uid))
    db.session.expire(target)        # its cached relationships still list rows already deleted above
    db.session.delete(target)
    return "deleted"


@superadmin_bp.get("/audit-log")
@superadmin_required
def audit_log():
    limit = request.args.get("limit", default=200, type=int)
    logs = AuditLog.query.order_by(AuditLog.created_at.desc()).limit(min(limit, 1000)).all()
    return jsonify({"audit_log": [l.as_dict() for l in logs]}), 200


@superadmin_bp.post("/create-admin")
@superadmin_required
def create_admin_directly():
    """Allows the Super Administrator to provision a brand-new Administrator
    account directly (rather than only promoting an existing student),
    consistent with FR-AUTH's note that Administrator accounts are
    provisioned manually rather than through public self-registration."""
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""

    if not name or len(name) < 2:
        return jsonify({"error": "Please provide a full name."}), 400
    if not is_valid_email(email):
        return jsonify({"error": "Please provide a valid email address."}), 400
    ok, msg = is_valid_password(password)
    if not ok:
        return jsonify({"error": msg}), 400
    if User.query.filter_by(email=email).first():
        return jsonify({"error": "Email already registered."}), 409

    admin = User(name=name, email=email, password_hash=hash_password(password), role=Role.ADMIN, email_verified=True, email_verified_at=utcnow())
    db.session.add(admin)
    db.session.commit()
    log_action(g.current_user, "create_admin", "user", admin.id, f"created admin {email}")
    send_admin_appointment_email(admin.email, admin.name)
    return jsonify({"message": f"Administrator account created for {name}.", "user": admin.to_dict()}), 201


@superadmin_bp.post("/users/<int:user_id>/force-logout")
@superadmin_required
def force_logout(user_id):
    """Bumps the target user's token_version, which instantly invalidates
    every JWT they currently hold (see app/utils/auth_utils.py) - the
    stateless-JWT equivalent of 'log this person out everywhere right
    now', useful for a compromised account or a departing Administrator."""
    target = db.session.get(User, user_id)
    if not target:
        return jsonify({"error": "User not found."}), 404
    try:
        ensure_mutable(target)
    except ProtectedAccountError as e:
        return jsonify({"error": str(e)}), 403

    target.token_version = (target.token_version or 0) + 1
    db.session.commit()
    log_action(g.current_user, "force_logout", "user", target.id, f"forced logout of {target.email}")
    if target.email_verified:
        send_account_event(target, "security_force_logout", "Security session change", "An administrator invalidated your active StudyPulse sessions. If you did not expect this, contact support.", critical=True, event_key=f"force-logout-{target.id}-{target.token_version}")
    return jsonify({"message": f"{target.name} has been logged out of all active sessions."}), 200


@superadmin_bp.get("/ip-bans")
@superadmin_required
def list_ip_bans():
    # Capped as a safety net against an unbounded pull; see the matching
    # note on /superadmin/users.
    bans = IPBan.query.order_by(IPBan.created_at.desc()).limit(5000).all()
    return jsonify({"ip_bans": [b.as_dict() for b in bans]}), 200


@superadmin_bp.post("/ip-bans")
@superadmin_required
def add_ip_ban():
    data = request.get_json(silent=True) or {}
    ip_address = (data.get("ip_address") or "").strip()
    reason = (data.get("reason") or "").strip()
    if not ip_address:
        return jsonify({"error": "An IP address is required."}), 400
    import ipaddress
    try:
        ip_address = str(ipaddress.ip_address(ip_address))
    except ValueError:
        return jsonify({"error": "That is not a valid IPv4 or IPv6 address."}), 400
    from app.services.access_control import _client_ip
    if ip_address == _client_ip():
        return jsonify({"error": "You cannot ban the address you are currently connected from."}), 400
    if IPBan.query.filter_by(ip_address=ip_address).first():
        return jsonify({"error": "This IP address is already banned."}), 409

    ban = IPBan(ip_address=ip_address, reason=reason, banned_by=g.current_user.id)
    db.session.add(ban)
    db.session.commit()
    log_action(g.current_user, "ban_ip", "ip_ban", ban.id, f"banned {ip_address}: {reason}")
    return jsonify({"message": f"{ip_address} has been banned.", "ip_ban": ban.as_dict()}), 201


@superadmin_bp.delete("/ip-bans/<int:ban_id>")
@superadmin_required
def remove_ip_ban(ban_id):
    ban = db.session.get(IPBan, ban_id)
    if not ban:
        return jsonify({"error": "Ban record not found."}), 404
    ip = ban.ip_address
    db.session.delete(ban)
    db.session.commit()
    log_action(g.current_user, "unban_ip", "ip_ban", ban_id, f"unbanned {ip}")
    return jsonify({"message": f"{ip} has been unbanned."}), 200

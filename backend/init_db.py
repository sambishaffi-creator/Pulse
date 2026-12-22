"""
Database bootstrap script.

Run this ONCE when setting up a new environment (it is also called
automatically by docker-compose / run.sh):

    python init_db.py

It will:
    1. Create all tables (if they do not already exist).
    2. Create the single, protected Super Administrator account from the
       SUPERADMIN_EMAIL / SUPERADMIN_PASSWORD / SUPERADMIN_NAME environment
       variables (see config.py for defaults). This is the ONLY place in
       the entire codebase that ever sets `is_protected = True` - no API
       route can create another protected account, which is what makes the
       Super Administrator invincible.
    3. Seed the default system setting for the mastery threshold.
    4. Seed a default set of subscription plans (for the M-Pesa/Daraja
       payment integration - see app/routes/payments.py), if none exist.

It is safe to run multiple times: it will not create a second Super
Administrator or duplicate settings.
"""
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app import create_app
from app.extensions import db
from sqlalchemy import inspect, text
from app.models import User, Role, SystemSetting, SubscriptionPlan
from app import feature_models  # noqa: F401  (registers extended models before create_all)
from app.utils.auth_utils import hash_password
from app.utils.time_utils import utcnow


def _ensure_incremental_schema(app):
    """Apply small additive schema changes for databases created by older
    builds. The project historically used db.create_all() at bootstrap, so
    create_all alone cannot add columns to already-existing production
    tables. This idempotent bridge keeps upgrades safe without destructive
    migrations; Flask-Migrate can still be used for future larger changes."""
    additions = {
        "users": {
            "ai_processing_opt_out": "BOOLEAN NOT NULL DEFAULT FALSE",
            "study_timer_enabled": "BOOLEAN NOT NULL DEFAULT TRUE",
            "max_study_session_minutes": "INTEGER NOT NULL DEFAULT 45",
            "email_verified": "BOOLEAN NOT NULL DEFAULT FALSE",
            "email_verified_at": "TIMESTAMP NULL",
            "email_study_reminders": "BOOLEAN NOT NULL DEFAULT TRUE",
            "email_quiz_reminders": "BOOLEAN NOT NULL DEFAULT TRUE",
            "email_promotional": "BOOLEAN NOT NULL DEFAULT FALSE",
            "email_product_announcements": "BOOLEAN NOT NULL DEFAULT TRUE",
            "email_progress_summaries": "BOOLEAN NOT NULL DEFAULT TRUE",
        },
        "questions": {
            "alternative_answers": "JSON NULL",
            "rubric": "JSON NULL",
            "options": "JSON NULL",
            "difficulty_level": "VARCHAR(10) NOT NULL DEFAULT 'Medium'",
        },
        "quiz_sessions": {
            "quiz_started_at": "TIMESTAMP NULL",
            "time_taken_seconds": "INTEGER NULL",
            "question_ids": "JSON NOT NULL DEFAULT '[]'",
        },
        "note_sections": {
            "page_number": "INTEGER NULL",
        },
        "concept_edges": {
            "evidence": "JSON NULL",
        },
        "learner_states": {
            "mastery_detail": "JSON NULL",
        },
        "semesters": {
            "program_id": "INTEGER NULL",
        },
        "schedule_entries": {
            "scheduled_start_time": "TIME NULL",
            "started_at": "TIMESTAMP NULL",
            "ended_at": "TIMESTAMP NULL",
            "is_paused": "BOOLEAN NOT NULL DEFAULT FALSE",
            "paused_at": "TIMESTAMP NULL",
            "total_paused_seconds": "INTEGER NOT NULL DEFAULT 0",
            "actual_duration_seconds": "INTEGER NULL",
            "extended_minutes": "INTEGER NOT NULL DEFAULT 0",
            "missed_notified": "BOOLEAN NOT NULL DEFAULT FALSE",
            "reminder_notified": "BOOLEAN NOT NULL DEFAULT FALSE",
            "allocated_section_id": "INTEGER NULL",
            "allocated_start_offset": "INTEGER NULL",
            "allocated_end_offset": "INTEGER NULL",
            "study_objective": "TEXT NULL",
            "study_action": "TEXT NULL",
            "success_check": "TEXT NULL",
            "allocation_reason": "TEXT NULL",
            "ai_planned": "BOOLEAN NOT NULL DEFAULT FALSE",
            "generation_batch": "INTEGER NOT NULL DEFAULT 1",
            "activity_type": "VARCHAR(30) NULL",
            "ai_confidence": "DOUBLE PRECISION NULL",
            "environment_plan": "JSON NULL",
            "scheduling_rationale": "JSON NULL",
        },
    }
    inspector = inspect(db.engine)
    for table, columns in additions.items():
        if table not in inspector.get_table_names():
            continue
        existing = {c["name"] for c in inspector.get_columns(table)}
        for column, definition in columns.items():
            if column in existing:
                continue
            # PostgreSQL accepts JSON directly; SQLite also accepts JSON as
            # an affinity/type name. For the legacy user boolean we explicitly
            # default to true at the application level for new installations,
            # while existing rows are enabled here after the column is added.
            sql = f'ALTER TABLE "{table}" ADD COLUMN "{column}" {definition}'
            with db.engine.begin() as conn:
                conn.execute(text(sql))
            if table == "users" and column == "study_timer_enabled":
                with db.engine.begin() as conn:
                    conn.execute(text('UPDATE "users" SET "study_timer_enabled" = TRUE WHERE "study_timer_enabled" IS FALSE'))
            print(f"[init_db] Added {table}.{column} for schema compatibility.")


def _sync_superadmin_email(app, superadmin):
    """Opt-in correction of a mistyped Super Administrator email (SUPERADMIN_SYNC_EMAIL=true).
    Only ever changes the protected account's email, and refuses if it would collide with another account."""
    from app.utils.validators import is_valid_email
    wanted = str(app.config.get("SUPERADMIN_EMAIL") or "").strip().lower()
    if not is_valid_email(wanted):
        print("[init_db] SUPERADMIN_SYNC_EMAIL is on, but SUPERADMIN_EMAIL is not a valid email. Nothing changed.")
        return
    if wanted == (superadmin.email or "").lower():
        print("[init_db] SUPERADMIN_SYNC_EMAIL is on; the email already matches. Nothing to change "
              "(you can remove SUPERADMIN_SYNC_EMAIL now).")
        return
    clash = User.query.filter(db.func.lower(User.email) == wanted, User.id != superadmin.id).first()
    if clash:
        print(f"[init_db] SUPERADMIN_SYNC_EMAIL is on, but another account already uses {wanted}. Nothing changed.")
        return
    old_email = superadmin.email
    superadmin.email = wanted
    superadmin.email_verified = True
    superadmin.email_verified_at = utcnow()
    db.session.commit()
    print(f"[init_db] Super Administrator email changed from {old_email} to {wanted}. "
          "Remove SUPERADMIN_SYNC_EMAIL from the environment now.")


def _normalise_superadmin_email(superadmin):
    """Repair an account seeded before the email was normalised: login compares against the
    lower-cased, trimmed address, so a stored 'Name@Mail.com' or 'name@mail.com ' could never sign in."""
    current = superadmin.email or ""
    fixed = current.strip().lower()
    if fixed == current or not fixed:
        return
    clash = User.query.filter(db.func.lower(User.email) == fixed, User.id != superadmin.id).first()
    if clash:
        print(f"[init_db] Super Administrator email {current!r} needs lower-casing but {fixed} is used by another account. Nothing changed.")
        return
    superadmin.email = fixed
    db.session.commit()
    print(f"[init_db] Super Administrator email normalised: {current!r} -> {fixed!r}")


def bootstrap(app=None):
    """Create tables and seed the protected Super Administrator / default
    settings. Accepts an already-constructed Flask app (used by the test
    suite, so tests exercise this exact function against a single,
    consistent app/db instead of this function silently creating its own
    separate one) and otherwise builds one the normal way."""
    if app is None:
        app = create_app(os.environ.get("FLASK_ENV", "development"))
    with app.app_context():
        db.create_all()
        _ensure_question_quality_columns()
        _ensure_incremental_schema(app)
        print("[init_db] Tables created (or already existed).")

        existing_superadmin = User.query.filter_by(is_protected=True).first()
        if existing_superadmin:
            if not existing_superadmin.email_verified:
                existing_superadmin.email_verified = True
                existing_superadmin.email_verified_at = utcnow()
                db.session.commit()
            _normalise_superadmin_email(existing_superadmin)
            print(f"[init_db] Protected Super Administrator already exists: {existing_superadmin.email}")
            if app.config.get("SUPERADMIN_SYNC_EMAIL"):
                _sync_superadmin_email(app, existing_superadmin)
        else:
            # Login lower-cases and trims the typed email, so the stored one must be stored the same way,
            # otherwise an email with a capital letter or a stray space can never match.
            email = str(app.config["SUPERADMIN_EMAIL"] or "").strip().lower()
            password = app.config["SUPERADMIN_PASSWORD"]
            # .env.example ships SUPERADMIN_PASSWORD as a long placeholder
            # string so it passes the plain length check below - that's
            # exactly long enough to be silently accepted and seeded as the
            # real password if init_db.py ever runs before an operator
            # finishes editing .env. Once seeded, the "only create if none
            # exists" guard above means no later .env edit ever changes it,
            # so this has to be caught here, before creation, not after.
            if password in {"GENERATE_A_UNIQUE_16_PLUS_CHARACTER_PASSWORD", "", "changeme", "password"}:
                print(
                    "[init_db] REFUSING to create the Super Administrator: "
                    "SUPERADMIN_PASSWORD in .env is still the placeholder value. "
                    "Set a real, unique password and re-run (or restart the stack)."
                )
                sys.exit(1)
            # If a non-protected account happens to already use this email,
            # we refuse to silently overwrite it - the operator must resolve
            # the conflict deliberately.
            conflicting = User.query.filter_by(email=email).first()
            if conflicting:
                print(f"[init_db] WARNING: an account already uses {email}. "
                      f"Change SUPERADMIN_EMAIL and re-run, or remove that account first.")
            else:
                superadmin = User(
                    name=app.config["SUPERADMIN_NAME"],
                    email=email,
                    password_hash=hash_password(app.config["SUPERADMIN_PASSWORD"]),
                    role=Role.SUPERADMIN,
                    is_protected=True,
                    is_active=True,
                    email_verified=True,
                    email_verified_at=utcnow(),
                )
                db.session.add(superadmin)
                db.session.commit()
                print(f"[init_db] Protected Super Administrator created: {email}")
                print("[init_db] IMPORTANT: change the default password after first login "
                      "if SUPERADMIN_PASSWORD was not set to a strong custom value.")

        if not db.session.get(SystemSetting, "mastery_threshold"):
            db.session.add(SystemSetting(key="mastery_threshold", value=str(app.config["DEFAULT_MASTERY_THRESHOLD"])))
            db.session.commit()
            print("[init_db] Default mastery threshold seeded (70%).")

        if SubscriptionPlan.query.count() == 0:
            db.session.add_all([
                SubscriptionPlan(name="Monthly", price_kes=150, duration_days=30,
                                  description="Unlimited units, uploads, and reports for 1 month."),
                SubscriptionPlan(name="Semester", price_kes=500, duration_days=120,
                                  description="Unlimited units, uploads, and reports for one semester."),
            ])
            db.session.commit()
            print("[init_db] Default subscription plans seeded (edit prices in the database or via a future admin UI).")

        print("[init_db] Database ready.")



def _ensure_question_quality_columns():
    """Backfill question-engine audit columns for existing deployments."""
    from sqlalchemy import inspect, text
    inspector = inspect(db.engine)
    if "questions" not in inspector.get_table_names():
        return
    existing = {c["name"] for c in inspector.get_columns("questions")}
    additions = {
        "source_excerpt": "TEXT",
        "validation_score": "NUMERIC(4,3) DEFAULT 0",
        "validation_status": "VARCHAR(20) DEFAULT 'validated'",
        "bloom_level": "VARCHAR(20)",
        "validation_issues": "JSON",
    }
    for name, ddl in additions.items():
        if name not in existing:
            db.session.execute(text(f"ALTER TABLE questions ADD COLUMN {name} {ddl}"))
    db.session.commit()


if __name__ == "__main__":
    bootstrap()

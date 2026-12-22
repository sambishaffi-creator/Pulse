"""
Reset the protected Super Administrator's password.

init_db.py only ever creates the Super Administrator account once; after
that, changing SUPERADMIN_EMAIL/SUPERADMIN_PASSWORD in .env has no effect on
the already-seeded account (by design - this file is the only place that
sets is_protected=True, and it deliberately never overwrites an existing
protected account). If you forgot the password, never set a real one before
the first boot (SUPERADMIN_PASSWORD's shipped placeholder value is long
enough to pass validation and get silently seeded as the real password if
init_db.py ran before you finished editing .env), or just want to rotate it,
this script is the supported way to do that without wiping the database.

Usage (inside the backend container or any environment with DATABASE access
configured the same way the app is):

    python reset_superadmin_password.py            # prompts (recommended)
    SUPERADMIN_NEW_PASSWORD='...' python reset_superadmin_password.py

Via Docker Compose, from the host (prompts; needs a TTY):

    docker compose exec backend python reset_superadmin_password.py

This only ever updates the single existing protected (is_protected=True)
account - it never creates one (use init_db.py for that) and never touches
SUPERADMIN_EMAIL. It also bumps token_version, which immediately invalidates
every existing login session for that account (the same mechanism
superadmin.py's "force logout" endpoint uses), since a password reset that
left old sessions valid would defeat the point of rotating the password.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app import create_app
from app.extensions import db
from app.models import User
from app.utils.auth_utils import hash_password
from app.utils.validators import is_valid_password


def main(app=None):
    # Prefer the environment or an interactive prompt: a password given as a
    # command-line argument is visible in shell history and the process list.
    if len(sys.argv) > 2:
        print(f"Usage: python {os.path.basename(__file__)}   (password via SUPERADMIN_NEW_PASSWORD or prompt)")
        sys.exit(1)
    if len(sys.argv) == 2:
        print("[reset_superadmin_password] Warning: passing the password as an argument exposes it in "
              "shell history. Prefer SUPERADMIN_NEW_PASSWORD or the interactive prompt.")
        new_password = sys.argv[1]
    elif os.environ.get("SUPERADMIN_NEW_PASSWORD"):
        new_password = os.environ["SUPERADMIN_NEW_PASSWORD"]
    else:
        import getpass
        new_password = getpass.getpass("New Super Administrator password (min 12 chars): ")
        if getpass.getpass("Repeat password: ") != new_password:
            print("[reset_superadmin_password] Passwords do not match.")
            sys.exit(1)
    if len(new_password) < 12:
        print("[reset_superadmin_password] Rejected: the Super Administrator password must be at least 12 characters.")
        sys.exit(1)
    ok, error = is_valid_password(new_password)
    if not ok:
        print(f"[reset_superadmin_password] Rejected: {error}")
        sys.exit(1)

    if app is None:
        app = create_app(os.environ.get("FLASK_ENV", "production"))
    with app.app_context():
        superadmin = User.query.filter_by(is_protected=True).first()
        if not superadmin:
            print(
                "[reset_superadmin_password] No protected Super Administrator exists yet. "
                "Run init_db.py first to create one."
            )
            sys.exit(1)

        stored_email = superadmin.email or ""
        superadmin.email = stored_email.strip().lower()  # login matches the trimmed, lower-cased address
        superadmin.password_hash = hash_password(new_password)
        superadmin.token_version += 1  # invalidate every existing session for this account
        superadmin.failed_login_attempts = 0
        superadmin.locked_until = None
        db.session.commit()
        print(f"[reset_superadmin_password] Stored email was {stored_email!r}; now {superadmin.email!r}. Sign in with exactly this address.")
        print(f"[reset_superadmin_password] Password updated for {superadmin.email}. All existing sessions for this account have been logged out.")


if __name__ == "__main__":
    main()

"""Container start-up: run migrations and seed data exactly once, even when
several backend replicas start at the same moment.

A PostgreSQL advisory lock makes the other replicas wait until the first one
has finished, instead of racing on `flask db upgrade` / the seed rows.
"""
import os
import sys

from sqlalchemy import text

LOCK_ID = 727274001  # arbitrary, app-specific


def main():
    from app import create_app
    from app.extensions import db
    from flask_migrate import upgrade
    import init_db

    app = create_app(os.environ.get("FLASK_ENV", "development"))
    with app.app_context():
        is_pg = db.engine.dialect.name == "postgresql"
        lock_conn = None
        if is_pg:
            lock_conn = db.engine.connect()
            lock_conn.execute(text("SELECT pg_advisory_lock(:id)"), {"id": LOCK_ID})
        try:
            upgrade()
            init_db.bootstrap(app)
        finally:
            if lock_conn is not None:
                lock_conn.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": LOCK_ID})
                lock_conn.close()
    print("[startup] migrations and seed data are up to date.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001 - make the reason obvious in container logs
        print(f"[startup] FAILED: {exc}", file=sys.stderr)
        raise

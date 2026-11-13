"""Restore (or just verify) a backup made by backup_database.py.

    python restore_database.py BACKUP_FILE --verify-only
    python restore_database.py BACKUP_FILE --target-db restore_test

Encrypted backups (.enc) need BACKUP_ENCRYPTION_PASSPHRASE. Restoring never
touches the live database: it needs an explicit --target-db that must be EMPTY
(create it first), so a mistake cannot overwrite production data.
"""
import argparse, gzip, os, subprocess, sys, tempfile


def _open_plain_sql(path):
    """Return the path of a gzip file holding the SQL (decrypting if needed)."""
    if not path.endswith(".enc"):
        return path, None
    passphrase = os.environ.get("BACKUP_ENCRYPTION_PASSPHRASE", "")
    if not passphrase:
        raise SystemExit("This backup is encrypted: set BACKUP_ENCRYPTION_PASSPHRASE.")
    from app.services.backup_crypto import decrypt_file, BackupCryptoError
    fd, tmp = tempfile.mkstemp(suffix=".sql.gz"); os.close(fd)
    try:
        decrypt_file(path, tmp, passphrase)
    except BackupCryptoError as exc:
        os.remove(tmp)
        raise SystemExit(f"Cannot decrypt backup: {exc}")
    return tmp, tmp


def verify(gz_path):
    """Fully read the dump and make sure it looks like a complete pg_dump."""
    statements, tables, complete = 0, 0, False
    with gzip.open(gz_path, "rt", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.startswith("CREATE TABLE"):
                tables += 1
            if line.startswith(("INSERT", "COPY")):
                statements += 1
            if "PostgreSQL database dump complete" in line:
                complete = True
    if not complete or tables == 0:
        raise SystemExit("Backup is incomplete or empty (no completion marker / no tables).")
    return {"tables": tables, "data_statements": statements}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("backup")
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--target-db")
    args = parser.parse_args()
    gz, tmp = _open_plain_sql(args.backup)
    try:
        info = verify(gz)
        print(f"[restore] backup verified: {info['tables']} tables, {info['data_statements']} data statements")
        if args.verify_only:
            return
        if not args.target_db:
            raise SystemExit("Give --target-db (an empty database) or use --verify-only.")
        env = os.environ.copy()
        env["PGPASSWORD"] = os.environ.get("POSTGRES_PASSWORD", "")
        base = ["--host", env["POSTGRES_HOST"], "--port", env.get("POSTGRES_PORT", "5432"), "--username", env["POSTGRES_USER"]]
        existing = subprocess.run(["psql", *base, "-d", args.target_db, "-tAc",
                                   "select count(*) from information_schema.tables where table_schema='public'"],
                                  env=env, capture_output=True, text=True)
        if existing.returncode != 0:
            raise SystemExit(f"Cannot open target database: {existing.stderr.strip()}")
        if int(existing.stdout.strip() or 0) > 0:
            raise SystemExit(f"Refusing to restore: {args.target_db} is not empty.")
        # Feed psql the DECOMPRESSED stream (handing it the gzip file object would pass the raw fd).
        proc = subprocess.Popen(["psql", *base, "-d", args.target_db, "-v", "ON_ERROR_STOP=1", "-q"],
                                env=env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        try:
            with gzip.open(gz, "rb") as fh:
                for block in iter(lambda: fh.read(1024 * 1024), b""):
                    proc.stdin.write(block)
        except BrokenPipeError:
            pass  # psql stopped early (ON_ERROR_STOP); its stderr explains why
        finally:
            try:
                proc.stdin.close()
            except BrokenPipeError:
                pass
        stderr = proc.stderr.read()
        if proc.wait() != 0:
            raise SystemExit("Restore failed: " + stderr.decode(errors="replace")[-400:])
        print(f"[restore] restored into {args.target_db}")
    finally:
        if tmp and os.path.exists(tmp):
            os.remove(tmp)


if __name__ == "__main__":
    sys.exit(main())

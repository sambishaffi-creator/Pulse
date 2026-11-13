"""Create a compressed PostgreSQL backup and optionally copy it off-site.

Usage: python backup_database.py
Designed for a cron/Kubernetes/Render job rather than the web process.
"""
import gzip, os, subprocess, tempfile, hashlib
from datetime import datetime, timezone


def _check_client_version(env):
    """pg_dump refuses to dump a server newer than itself; fail with a clear message."""
    import re
    out = subprocess.run(["pg_dump", "--version"], capture_output=True, text=True, check=True).stdout
    client_major = int(re.search(r"(\d+)", out.split()[-1]).group(1))
    import psycopg2
    conn = psycopg2.connect(host=env["POSTGRES_HOST"], port=env.get("POSTGRES_PORT", "5432"), user=env["POSTGRES_USER"],
                            password=env.get("PGPASSWORD", ""), dbname=env["POSTGRES_DB"], connect_timeout=10)
    try:
        cur = conn.cursor(); cur.execute("SHOW server_version_num")
        server_major = int(cur.fetchone()[0]) // 10000
    finally:
        conn.close()
    if client_major < server_major:
        raise SystemExit(f"pg_dump {client_major} is older than the PostgreSQL {server_major} server; "
                         f"install postgresql-client-{server_major} in the backend image.")


def main():
    required = ["POSTGRES_HOST", "POSTGRES_USER", "POSTGRES_DB"]
    missing = [k for k in required if not os.environ.get(k)]
    if missing:
        raise SystemExit("Missing database settings: " + ", ".join(missing))
    folder = os.environ.get("DB_BACKUP_FOLDER", "/app/backups/database")
    os.makedirs(folder, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = os.path.join(folder, f"studypulse-{stamp}.sql.gz")
    env = os.environ.copy()
    env["PGPASSWORD"] = os.environ.get("POSTGRES_PASSWORD", "")
    cmd = ["pg_dump", "--no-owner", "--no-privileges", "--format=plain", "--host", env["POSTGRES_HOST"], "--port", env.get("POSTGRES_PORT", "5432"), "--username", env["POSTGRES_USER"], env["POSTGRES_DB"]]
    _check_client_version(env)
    fd, tmp = tempfile.mkstemp(suffix=".sql.gz", dir=folder); os.close(fd)
    try:
        # Stream pg_dump's stdout THROUGH the gzip writer. (Passing the gzip file
        # object as stdout hands pg_dump the raw file descriptor, so it writes plain
        # SQL straight into the .gz file and bypasses compression entirely.)
        with gzip.open(tmp, "wb") as out:
            proc = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            for block in iter(lambda: proc.stdout.read(1024 * 1024), b""):
                out.write(block)
            stderr = proc.stderr.read()
            if proc.wait() != 0:
                raise SystemExit("pg_dump failed: " + stderr.decode(errors="replace")[-400:])
        os.replace(tmp, target)
    finally:
        if os.path.exists(tmp): os.remove(tmp)
    passphrase = os.environ.get("BACKUP_ENCRYPTION_PASSPHRASE", "")
    if passphrase:
        from app.services.backup_crypto import encrypt_file
        encrypted = target + ".enc"
        encrypt_file(target, encrypted, passphrase)
        os.remove(target)  # never leave the plaintext dump next to the encrypted one
        target = encrypted
    else:
        print("[backup] WARNING: BACKUP_ENCRYPTION_PASSPHRASE is not set - this backup is NOT encrypted.")
    with open(target, "rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    print(f"[backup] created {target} sha256={digest}")
    if os.environ.get("BACKUP_S3_BUCKET"):
        import boto3
        kwargs = {"aws_access_key_id": os.environ.get("S3_ACCESS_KEY_ID"), "aws_secret_access_key": os.environ.get("S3_SECRET_ACCESS_KEY"), "region_name": os.environ.get("S3_REGION", "us-east-1")}
        if os.environ.get("S3_ENDPOINT_URL"): kwargs["endpoint_url"] = os.environ["S3_ENDPOINT_URL"]
        client = boto3.client("s3", **kwargs)
        key = f"{os.environ.get('BACKUP_S3_PREFIX', 'studypulse-backups')}/database/{os.path.basename(target)}"
        client.upload_file(target, os.environ["BACKUP_S3_BUCKET"], key, ExtraArgs={"ServerSideEncryption": os.environ.get("BACKUP_S3_SSE", "AES256")})
        print(f"[backup] off-site copy s3://{os.environ['BACKUP_S3_BUCKET']}/{key}")
    return target


if __name__ == "__main__":
    main()

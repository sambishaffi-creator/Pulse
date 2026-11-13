"""Opens untrusted uploads in a separate, locked-down process.

Why: a study file is written by a stranger. Reading it needs C libraries (MuPDF, Tesseract, antiword, ...) and a flaw in any
of them, or a "decompression bomb", must not be able to hurt the website. So the web app NEVER parses an upload itself. It
starts app/services/sandbox_worker.py as a child process that

  * gets NO secrets: an empty environment (no database password, no SECRET_KEY, no AI or M-Pesa keys);
  * has hard limits: memory, CPU seconds, output file size, open files, wall-clock time, and no core dumps;
  * runs in its own session, in an empty temporary folder that is deleted afterwards;
  * is killed (with everything it started) if it crashes, hangs or goes over a limit. The website carries on.

Honest limits: this contains crashes, hangs, memory bombs and secret theft, and it rejects files with active content. It is
not a full operating-system sandbox. For that, run the worker as a different low-privilege OS user or in a separate container
with no network and a read-only file system.
"""
import io
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import tempfile

from flask import current_app

log = logging.getLogger(__name__)
BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class SandboxError(Exception):
    """The worker crashed, timed out, ran out of resources, or gave no answer."""


def _limits(memory_mb, cpu_seconds):
    def apply():
        import resource
        os.setsid()                                                        # own process group, so it can be killed as a whole
        resource.setrlimit(resource.RLIMIT_AS, (memory_mb * 1024 * 1024,) * 2)
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds + 5))
        resource.setrlimit(resource.RLIMIT_FSIZE, (300 * 1024 * 1024,) * 2)
        resource.setrlimit(resource.RLIMIT_NOFILE, (256, 256))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        try:                                                               # Linux: the child can never gain privileges
            import ctypes
            ctypes.CDLL(None).prctl(38, 1, 0, 0, 0)                       # PR_SET_NO_NEW_PRIVS
        except Exception:
            pass
    return apply


def _env(workdir):
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": workdir, "TMPDIR": workdir,
           "PYTHONPATH": BACKEND_ROOT, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONHASHSEED": "0"}
    for name in ("OCR_ENABLED", "OCR_LANGUAGE", "OCR_MIN_TEXT_CHARS", "OCR_MAX_PAGES", "OCR_DPI", "TESSDATA_PREFIX"):   # settings only
        if os.environ.get(name):
            env[name] = os.environ[name]
    return env


def _run(command, source, *, with_output=False, timeout=None):
    cfg = current_app.config
    timeout = timeout or int(cfg.get("SANDBOX_TIMEOUT_SECONDS", 120))
    memory_mb = int(cfg.get("SANDBOX_MEMORY_MB", 2048))
    workdir = tempfile.mkdtemp(prefix="sp-sandbox-")
    result_file = os.path.join(workdir, "result.json")
    out_file = os.path.join(workdir, "shrunk.bin")
    argv = [sys.executable, "-m", "app.services.sandbox_worker", command, source, result_file] + ([out_file] if with_output else [])
    proc = None
    try:
        proc = subprocess.Popen(argv, cwd=workdir, env=_env(workdir), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.PIPE, preexec_fn=_limits(memory_mb, max(10, timeout - 5)))
        try:
            _stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            raise SandboxError(f"timed out after {timeout}s")
        if proc.returncode != 0 or not os.path.exists(result_file):
            tail = (stderr or b"").decode("utf-8", "replace").strip().splitlines()[-1:] or [""]
            raise SandboxError(f"worker exited with code {proc.returncode}: {tail[0][:200]}")
        with open(result_file, encoding="utf-8") as f:
            data = json.load(f)
        if with_output and data.get("compressed") and os.path.exists(out_file):
            with open(out_file, "rb") as f:
                data["compressed_bytes"] = f.read()
        return data
    finally:
        if proc is not None and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)                        # kill the worker and anything it started
            except (ProcessLookupError, PermissionError):
                pass
            proc.wait()
        shutil.rmtree(workdir, ignore_errors=True)


def enabled():
    return bool(current_app.config.get("SANDBOX_UPLOADS", True))


def screen_upload(file_storage, extension, *, compress=True):
    """Check an upload for active content and shrink it, entirely inside the sandbox.

    Returns {"ok": bool, "reason": str, "stats": {...}}. On "ok", file_storage.stream holds the (possibly smaller) bytes."""
    ext = (extension or "").lower().lstrip(".")
    stream = file_storage.stream
    stream.seek(0)
    original = stream.read()
    stream.seek(0)
    stats = {"original": len(original), "stored": len(original), "saved_percent": 0.0, "compressed": False}
    holder = tempfile.mkdtemp(prefix="sp-incoming-")
    try:
        path = os.path.join(holder, f"upload.{ext}")
        with open(path, "wb") as f:
            f.write(original)
        os.chmod(path, 0o600)
        try:
            verdict = _run("screen", path, with_output=compress)
        except SandboxError as exc:
            # Fail CLOSED: a file we could not inspect safely is a file we do not keep.
            log.warning("[sandbox] could not inspect an upload (%s): %s", ext, exc)
            return {"ok": False, "reason": "This file could not be checked safely, so it was not accepted. "
                                           "Try exporting it again as a plain PDF or Word file.", "stats": stats}
        if not verdict.get("ok"):
            return {"ok": False, "reason": verdict.get("reason") or "This file was not accepted.", "stats": stats}
        smaller = verdict.get("compressed_bytes")
        if smaller:
            file_storage.stream = io.BytesIO(smaller)
            stats.update(stored=len(smaller), compressed=True, saved_percent=round(100 * (1 - len(smaller) / len(original)), 1))
        return {"ok": True, "reason": "", "stats": stats}
    finally:
        shutil.rmtree(holder, ignore_errors=True)


def extract_document_text(path):
    """Readable text of a stored upload, read inside the sandbox. Returns "" when it cannot be read (same as before)."""
    if not enabled():
        from app.services.pdf_service import extract_document_text as direct
        return direct(path)
    try:
        return _run("text", path).get("text", "")
    except SandboxError as exc:
        log.warning("[sandbox] text extraction failed for %s: %s", os.path.basename(path), exc)
        return ""


def extract_structure(path):
    if not enabled():
        from app.services.pdf_service import extract_structure as direct
        return direct(path)
    try:
        return _run("structure", path).get("structure", {})
    except SandboxError as exc:
        log.warning("[sandbox] structure extraction failed for %s: %s", os.path.basename(path), exc)
        return {}

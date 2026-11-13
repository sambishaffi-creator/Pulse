"""Hostile files and a hostile parser. Every 'malicious' file here is inert: it only has the *markers* of active content."""
import io
import os
import textwrap
import zipfile

import pytest
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, TextStringObject

from app.models import PDFUpload
from app.services import sandbox
from tests.conftest import auth_headers
from tests.test_upload_pipeline import _docx_bytes, folders  # noqa: F401
from tests.test_uploads_v14 import _post, topic  # noqa: F401  (fixtures)


# ---- builders for hostile (inert) files ------------------------------------------------------------------

def _pdf(mutate=None, encrypt=False):
    w = PdfWriter(); w.add_blank_page(300, 300)
    if mutate: mutate(w)
    if encrypt: w.encrypt("secret")
    out = io.BytesIO(); w.write(out); return out.getvalue()


def _pdf_js(): return _pdf(lambda w: w.add_js("app.alert('hello');"))
def _pdf_attachment(): return _pdf(lambda w: w.add_attachment("run.exe", b"MZ\x90\x00 not really a program"))
def _pdf_launch():
    def m(w):
        w._root_object[NameObject("/OpenAction")] = DictionaryObject({NameObject("/S"): NameObject("/Launch"), NameObject("/F"): TextStringObject("calc.exe")})
    return _pdf(m)
def _pdf_openaction_javascript():
    def m(w):
        w._root_object[NameObject("/OpenAction")] = DictionaryObject({NameObject("/S"): NameObject("/JavaScript"), NameObject("/JS"): TextStringObject("this.print()")})
    return _pdf(m)


def _zip_with(base, extra):
    src = zipfile.ZipFile(io.BytesIO(base)); out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for item in src.infolist(): z.writestr(item, src.read(item.filename))
        for name, data in extra.items(): z.writestr(name, data)
    return out.getvalue()


HOSTILE = [
    ("script.pdf", _pdf_js, "scripts"),
    ("attached.pdf", _pdf_attachment, "attached"),
    ("launch.pdf", _pdf_launch, "scripts"),
    ("openjs.pdf", _pdf_openaction_javascript, "scripts"),
    ("obfuscated.pdf", lambda: _pdf(lambda w: w._root_object.update({NameObject("/OpenAction"): DictionaryObject({NameObject("/S"): NameObject("/J#61vaScript"), NameObject("/JS"): TextStringObject("x")})})), "scripts"),
    ("locked.pdf", lambda: _pdf(encrypt=True), "Password"),
    ("macro.docx", lambda: _zip_with(_docx_bytes(), {"word/vbaProject.bin": b"\xd0\xcf\x11\xe0 macro"}), "macros"),
    ("ole.docx", lambda: _zip_with(_docx_bytes(), {"word/embeddings/oleObject1.bin": b"OLE"}), "macros"),
    ("activex.docx", lambda: _zip_with(_docx_bytes(), {"word/activeX/activeX1.xml": b"<x/>"}), "macros"),
    ("dropper.docx", lambda: _zip_with(_docx_bytes(), {"word/payload.exe": b"MZ"}), "macros"),
    ("traversal.docx", lambda: _zip_with(_docx_bytes(), {"../../etc/cron.d/evil": b"* * * * * x"}), "unsafe"),
    ("old.doc", lambda: b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64 + "_VBA_PROJECT".encode() + b"\x00" * 64, "macros"),
    ("object.rtf", lambda: b"{\\rtf1\\ansi {\\object\\objemb {\\*\\objdata 0105000002000000}} hello}", "embedded"),
    ("binary.txt", lambda: b"MZ\x90\x00\x03\x00\x00\x00\x04\x00" + bytes(range(256)) * 20, "binary"),
    ("fake.png", lambda: b"MZ" + b"\x00" * 500, "image"),
    ("jpg_named_png.png", lambda: __import__("PIL.Image", fromlist=["Image"]).new("RGB", (400, 300), (250, 250, 250)).save(b := io.BytesIO(), "JPEG") or b.getvalue(), "match"),
]


@pytest.mark.parametrize("name,build,expect", HOSTILE, ids=[h[0] for h in HOSTILE])
def test_hostile_files_are_refused_before_anything_is_stored(client, topic, name, build, expect):
    student, t = topic
    r = _post(client, student, t, name, build())
    assert r.status_code == 400, (name, r.status_code, r.get_data(as_text=True)[:200])
    assert expect.lower() in r.get_json()["error"].lower()
    assert PDFUpload.query.filter_by(topic_id=t.id).count() == 0                 # nothing saved, nothing queued


def test_a_clean_pdf_a_clean_docx_and_a_normal_photo_are_still_accepted(client, topic, monkeypatch):
    student, t = topic
    from app import tasks
    class Done: result = {"message": "ok", "questions_generated": 0}
    monkeypatch.setattr(tasks.process_pdf_upload_task, "delay", lambda upload_id: Done())
    photo = io.BytesIO(); __import__("PIL.Image", fromlist=["Image"]).new("RGB", (400, 300), (255, 255, 255)).save(photo, "JPEG")
    for name, data in (("clean.pdf", _pdf()), ("clean.docx", _docx_bytes()), ("page.jpg", photo.getvalue())):
        r = _post(client, student, t, name, data)
        assert r.status_code in (201, 202), (name, r.get_data(as_text=True)[:200])
    assert PDFUpload.query.filter_by(topic_id=t.id).count() == 3


# ---- the isolated process itself ------------------------------------------------------------------------

@pytest.fixture()
def fake_worker(tmp_path, monkeypatch):
    """Lets a test replace the worker with a misbehaving one (the real code path: same launcher, same limits)."""
    root = tmp_path / "fake"
    (root / "app" / "services").mkdir(parents=True)
    (root / "app" / "__init__.py").write_text(""); (root / "app" / "services" / "__init__.py").write_text("")
    monkeypatch.setattr(sandbox, "BACKEND_ROOT", str(root))
    def install(body):
        (root / "app" / "services" / "sandbox_worker.py").write_text(textwrap.dedent(body))
    return install


def test_a_parser_that_hangs_is_killed_and_the_app_carries_on(app, fake_worker, tmp_path):
    fake_worker("import time\ntime.sleep(60)\n")
    f = tmp_path / "a.pdf"; f.write_bytes(b"%PDF-1.4")
    with app.app_context(), pytest.raises(sandbox.SandboxError, match="timed out"):
        sandbox._run("text", str(f), timeout=2)


def test_a_parser_that_crashes_hard_cannot_take_the_app_down(app, fake_worker, tmp_path):
    fake_worker("import os\nos.abort()\n")                       # like a segfault in a C library
    f = tmp_path / "a.pdf"; f.write_bytes(b"%PDF-1.4")
    with app.app_context():
        assert sandbox.extract_document_text(str(f)) == ""        # reads as "no text", exactly like a corrupt file
        assert sandbox.extract_structure(str(f)) == {}


def test_a_parser_that_eats_all_memory_is_stopped_by_the_limit(app, fake_worker, tmp_path):
    fake_worker("x = bytearray(6 * 1024 ** 3)\n")                  # asks for 6 GB; the limit is 2 GB
    f = tmp_path / "a.pdf"; f.write_bytes(b"%PDF-1.4")
    with app.app_context(), pytest.raises(sandbox.SandboxError):
        sandbox._run("text", str(f), timeout=20)


def test_the_parser_cannot_see_the_applications_secrets(app, fake_worker, tmp_path, monkeypatch):
    for name in ("SECRET_KEY", "JWT_SECRET_KEY", "DATABASE_URL", "AI_API_KEY", "DARAJA_CONSUMER_SECRET", "CLOUDINARY_API_SECRET"):
        monkeypatch.setenv(name, "TOP-SECRET-VALUE")
    fake_worker('import json, os, sys\njson.dump({"text": json.dumps({"env": dict(os.environ), "cwd": os.getcwd()})}, open(sys.argv[3], "w"))\n')
    f = tmp_path / "a.pdf"; f.write_bytes(b"%PDF-1.4")
    import json
    with app.app_context():
        seen = json.loads(sandbox.extract_document_text(str(f)))
    assert "TOP-SECRET-VALUE" not in json.dumps(seen)
    assert not any(k in seen["env"] for k in ("SECRET_KEY", "DATABASE_URL", "AI_API_KEY", "JWT_SECRET_KEY"))
    assert seen["cwd"].startswith(os.path.realpath(tmp_path).rsplit("/", 1)[0]) is False and "sp-sandbox-" in seen["cwd"]   # an empty private folder


def test_an_upload_that_crashes_the_inspector_is_refused_not_stored(app, client, topic, fake_worker):
    fake_worker("import os\nos.abort()\n")
    student, t = topic
    r = _post(client, student, t, "evil.pdf", _pdf())
    assert r.status_code == 400 and "could not be checked" in r.get_json()["error"]
    assert PDFUpload.query.filter_by(topic_id=t.id).count() == 0

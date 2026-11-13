"""Regression: uploading a document failed with "Object of type set is not JSON serializable".

The document readers return `bold_terms` as a Python set, and the backup step that saves the
document's structure could not write a set as JSON. Every upload that reached that step failed.
Seen on the live Render deploy on 22 Oct 2026 (task process_pdf_upload, snapshot_json).
"""
import datetime as dt
import io
import json
import os

import pytest

from app.extensions import db as _db
from app.models import PDFUpload, Semester, Topic, Unit
from app.services import backup_service
from app.utils.time_utils import local_today
from tests.conftest import auth_headers, make_user


@pytest.fixture()
def folders(app, tmp_path):
    for key, name in (("UPLOAD_FOLDER", "up"), ("BACKUP_FOLDER", "bk")):
        d = tmp_path / name
        d.mkdir()
        app.config[key] = str(d)
    app.config["STORAGE_BACKEND"] = "local"
    return tmp_path


# ---- the small unit: the JSON writer itself -----------------------------------------------

def test_snapshot_json_accepts_a_set(app, folders):
    artifact = backup_service.snapshot_json(1, "structure", {"bold_terms": {"mitochondria", "atp"}, "tables": []})
    data = json.loads(backup_service.read_artifact(artifact).decode("utf-8"))
    assert data["bold_terms"] == ["atp", "mitochondria"]   # a sorted list, the same shape a reload sees


def test_snapshot_json_is_the_same_bytes_for_the_same_set(app, folders):
    # Sets have no fixed order; the saved bytes must not depend on it (otherwise every retry
    # would store a "new" artifact instead of recognising the existing one).
    a = backup_service.snapshot_json(2, "structure", {"bold_terms": {"b", "a", "c"}})
    b = backup_service.snapshot_json(2, "structure", {"bold_terms": {"c", "a", "b"}})
    assert a.sha256 == b.sha256


def test_snapshot_json_still_rejects_things_it_cannot_write(app, folders):
    with pytest.raises(TypeError):
        backup_service.snapshot_json(3, "structure", {"oops": object()})


# ---- the whole path: upload a real Word file through the API ------------------------------

def _docx_bytes():
    from docx import Document
    doc = Document()
    doc.add_heading("Cell biology", level=1)
    p = doc.add_paragraph()
    p.add_run("Mitochondria").bold = True
    p.add_run(" are organelles that generate ATP through cellular respiration, which supplies energy to the cell. ")
    p.add_run("The nucleus stores the genetic material of the cell and controls what the cell does. "
              "Ribosomes build proteins from amino acids by reading messenger RNA in the cytoplasm.")
    doc.add_heading("Membranes", level=1)
    doc.add_paragraph("The cell membrane is selectively permeable, so it controls which substances enter and leave the cell. "
                      "Osmosis is the movement of water across a membrane from low solute concentration to high.")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_uploading_a_word_file_with_bold_terms_completes(app, client, folders):
    student = make_user(_db, email="uploader@example.com")
    sem = Semester(user_id=student.id, semester_name="S", start_date=local_today(), end_date=local_today() + dt.timedelta(days=30))
    _db.session.add(sem); _db.session.flush()
    unit = Unit(semester_id=sem.id, unit_name="Biology", difficulty_level="Medium", exam_date=local_today() + dt.timedelta(days=9))
    _db.session.add(unit); _db.session.flush()
    topic = Topic(unit_id=unit.id, topic_name="Cells")
    _db.session.add(topic); _db.session.commit()

    resp = client.post(
        f"/api/topics/{topic.id}/upload", headers=auth_headers(student), content_type="multipart/form-data",
        data={"file": (io.BytesIO(_docx_bytes()), "cells.docx")},
    )
    assert resp.status_code == 201, resp.get_data(as_text=True)

    upload = PDFUpload.query.filter_by(topic_id=topic.id).one()
    assert upload.status != "Processing"           # it finished instead of retrying forever
    structure = backup_service.latest_artifact(upload.id, "structure")
    assert structure is not None
    saved = json.loads(backup_service.read_artifact(structure).decode("utf-8"))
    assert "Mitochondria" in saved["bold_terms"]


# ---- second bug found by the test above: zip-based files were saved damaged -----------------

@pytest.mark.parametrize("name", ["notes.docx", "slides.pptx", "sheet.xlsx"])
def test_validation_leaves_zip_based_uploads_rewound(name):
    """The safety check opens Office files as zips; it must rewind so the saved copy is whole."""
    import zipfile
    from werkzeug.datastructures import FileStorage
    from app.services.security import validate_academic_upload

    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as z:
        z.writestr("[Content_Types].xml", "<x/>")
        z.writestr("word/document.xml", "<doc>" + "hello " * 500 + "</doc>")
    data = raw.getvalue()
    storage = FileStorage(stream=io.BytesIO(data), filename=name)
    ok, msg = validate_academic_upload(storage, {"docx", "pptx", "xlsx"}, 20 * 1024 * 1024)
    assert ok, msg
    assert storage.stream.tell() == 0
    assert storage.stream.read() == data


# ---- Fill-in-the-blank must never blank out a list number ("2) Gives detailed information ...") ----
def test_blank_picker_skips_list_markers():
    from app.services.question_engine import _pick_blankable_token
    assert _pick_blankable_token("2) Gives detailed information about the existing system Disadvantages 1) Time consuming") is None
    assert _pick_blankable_token("Inaccurately described work can easily be identified 4) Is relatively cheap compared to other methods") is None
    assert _pick_blankable_token("4. Is cheap and quick to run in the field today") is None


def test_blank_picker_still_blanks_real_facts():
    from app.services.question_engine import _pick_blankable_token
    m = _pick_blankable_token("These discounts are only given if the customer's account is less than 4 weeks in arrears")
    assert m is not None and m.group(0) == "4"
    m = _pick_blankable_token("There are three types of sampling used in practice today.")
    assert m is not None and m.group(0).lower() == "three"


def test_generated_questions_never_blank_a_list_marker():
    from app.services.question_engine import generate_questions
    notes = ("Advantages 1) Gives detailed information about the existing system in the organisation. "
             "2) Inaccurately described work can easily be identified by the analyst. "
             "3) Is relatively cheap compared to other methods e.g. use of questionnaires. "
             "Disadvantages 1) Time consuming if documents to be reviewed are many in the department. "
             "2) The information obtained may be outdated by the time it is reviewed by analysts.")
    for q in generate_questions(notes, max_questions=20):
        assert "_____)" not in q["question_text"], q["question_text"]

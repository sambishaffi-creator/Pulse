"""Several documents at once, compression, and past papers submitted for the Exam Lab."""
import datetime as dt
import io
import os

import pytest
from PIL import Image

from app.extensions import db as _db
from app.feature_models import ContentArtifact, QuestionProvenance
from app.models import PDFUpload, Question, Semester, Topic, Unit
from app.services import compression
from app.utils.time_utils import local_today
from tests.conftest import auth_headers, make_user
from tests.test_upload_pipeline import _docx_bytes, folders  # noqa: F401  (fixture re-used)


class FakeFile:
    def __init__(self, data):
        self.stream = io.BytesIO(data)


def _noisy_jpeg(side=3600, quality=95):
    img = Image.effect_noise((side, side), 90).convert("RGB")
    out = io.BytesIO(); img.save(out, "JPEG", quality=quality)
    return out.getvalue()


# ---- compression -----------------------------------------------------------------------------------

def test_a_big_phone_photo_is_resized_and_much_smaller_and_still_a_valid_image():
    data = _noisy_jpeg()
    f = FakeFile(data)
    stats = compression.compress_upload(f, "jpg")
    assert stats["compressed"] and stats["stored"] < stats["original"] * 0.8
    img = Image.open(io.BytesIO(f.stream.read()))
    assert max(img.size) == compression.MAX_IMAGE_SIDE and img.format == "JPEG"


def test_a_small_file_is_left_exactly_as_it_was():
    out = io.BytesIO(); Image.new("RGB", (300, 200), (255, 255, 255)).save(out, "PNG", optimize=True)
    f = FakeFile(out.getvalue())
    stats = compression.compress_upload(f, "png")
    assert not stats["compressed"] and f.stream.read() == out.getvalue()


@pytest.mark.parametrize("ext", ["jpg", "png", "pdf"])
def test_a_damaged_file_never_breaks_the_upload(ext):
    f = FakeFile(b"this is not really a " + ext.encode())
    stats = compression.compress_upload(f, ext)
    assert not stats["compressed"] and f.stream.read() == b"this is not really a " + ext.encode()


def test_other_formats_are_not_touched():
    f = FakeFile(b"PK\x03\x04 pretend docx")
    assert not compression.compress_upload(f, "docx")["compressed"]


def test_a_pdf_stays_a_readable_pdf():
    import fitz
    doc = fitz.open(); page = doc.new_page(); page.insert_text((72, 72), "Question 1. Define osmosis.")
    raw = doc.tobytes(); doc.close()
    f = FakeFile(raw)
    compression.compress_upload(f, "pdf")
    again = fitz.open(stream=f.stream.read(), filetype="pdf")
    assert "osmosis" in again[0].get_text()


# ---- uploading --------------------------------------------------------------------------------------

@pytest.fixture()
def topic(app, folders):  # noqa: F811
    student = make_user(_db, email="multi@example.com")
    sem = Semester(user_id=student.id, semester_name="S", start_date=local_today(), end_date=local_today() + dt.timedelta(days=30))
    _db.session.add(sem); _db.session.flush()
    unit = Unit(semester_id=sem.id, unit_name="Biology", difficulty_level="Medium", exam_date=local_today() + dt.timedelta(days=9))
    _db.session.add(unit); _db.session.flush()
    t = Topic(unit_id=unit.id, topic_name="Cells")
    _db.session.add(t); _db.session.commit()
    return student, t


def _post(client, student, topic, name, data, **form):
    return client.post(f"/api/topics/{topic.id}/upload", headers=auth_headers(student), content_type="multipart/form-data",
                       data={"file": (io.BytesIO(data), name), **form})


def test_several_documents_can_be_uploaded_one_after_another(client, topic):
    student, t = topic
    for i in range(1, 4):                                             # three files from one batch
        r = _post(client, student, t, f"notes{i}.docx", _docx_bytes())
        assert r.status_code in (201, 202), r.get_data(as_text=True)
    assert PDFUpload.query.filter_by(topic_id=t.id).count() == 3


def test_an_uploaded_photo_is_stored_compressed_and_the_answer_says_so(client, topic, monkeypatch):
    student, t = topic
    from app import tasks                      # this test is about storage; skip reading the (text-free) test photo
    class Done:
        result = {"message": "ok", "questions_generated": 0}
    monkeypatch.setattr(tasks.process_pdf_upload_task, "delay", lambda upload_id: Done())
    r = _post(client, student, t, "paper.jpg", _noisy_jpeg())
    assert r.status_code in (201, 202), r.get_data(as_text=True)
    info = r.get_json()["compression"]
    assert info["compressed"] and info["stored"] < info["original"]
    saved = PDFUpload.query.filter_by(topic_id=t.id).one().stored_path
    assert os.path.getsize(saved) == info["stored"]


def test_a_past_paper_is_marked_as_one_and_its_questions_are_tagged(client, topic):
    student, t = topic
    r = _post(client, student, t, "2023-paper.docx", _docx_bytes(), kind="past_paper", exam_year="2023")
    assert r.status_code in (201, 202), r.get_data(as_text=True)
    assert r.get_json()["kind"] == "past_paper"
    art = ContentArtifact.query.filter_by(topic_id=t.id).one()
    assert art.artifact_type == "past_paper" and art.metadata_json["exam_year"] == 2023
    tags = {p.authenticity for p in QuestionProvenance.query.join(Question).filter(Question.topic_id == t.id).all()}
    assert tags <= {"STUDENT_SUBMITTED"}                              # never "AUTHENTIC": the student's own claim


def test_ordinary_notes_stay_ordinary_and_a_silly_year_is_ignored(client, topic):
    student, t = topic
    r = _post(client, student, t, "notes.docx", _docx_bytes(), kind="whatever", exam_year="99999")
    assert r.get_json()["kind"] == "study_document"
    assert ContentArtifact.query.filter_by(topic_id=t.id).one().metadata_json["exam_year"] is None

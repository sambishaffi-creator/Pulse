"""AI-written questions: every one is checked against the notes before a student can see it."""
import datetime as dt
import io
import json

import pytest
import requests

from app.extensions import db as _db
from app.models import PDFUpload, Question, Semester, Topic, Unit
from app.services import ai_service, ai_question_service as aq
from app.utils.time_utils import local_today
from tests.conftest import auth_headers, make_user
from tests.test_upload_pipeline import _docx_bytes, folders  # noqa: F401  (fixture re-used)

NOTES = ("Mitochondria are organelles that generate ATP through cellular respiration, which supplies energy to the cell. "
         "The nucleus stores the genetic material of the cell and controls what the cell does. "
         "Ribosomes build proteins from amino acids by reading messenger RNA in the cytoplasm. " * 2)
NORM = aq._norm(NOTES)

GOOD = {
    "question_text": "Which organelle generates ATP through cellular respiration?",
    "question_type": "recall", "correct_answer": "Mitochondria", "difficulty": "Easy", "bloom_level": "remember",
    "source_quote": "Mitochondria are organelles that generate ATP through cellular respiration",
}


# ---- the checks on a single AI-written question -------------------------------------------

def test_a_good_question_is_accepted():
    q, reason = aq.clean_question(GOOD, NORM)
    assert reason is None and q["correct_answer"] == "Mitochondria" and q["difficulty_level"] == "Easy"


@pytest.mark.parametrize("change,reason", [
    ({"source_quote": "Chloroplasts convert sunlight into glucose in plant leaves"}, "quote_not_in_notes"),
    ({"source_quote": ""}, "quote_not_in_notes"),
    ({"correct_answer": "Chloroplasts and vacuoles in plant cells"}, "answer_not_supported_by_notes"),
    ({"question_text": "According to the passage, which organelle makes ATP?"}, "not_self_contained"),
    ({"question_text": "2) Which organelle generates ATP in the cell?"}, "starts_with_list_marker"),
    ({"question_text": "Why?"}, "bad_question_length"),
])
def test_bad_questions_are_rejected_with_a_reason(change, reason):
    q, why = aq.clean_question({**GOOD, **change}, NORM)
    assert q is None and why == reason


def test_multiple_choice_needs_four_distinct_options_with_the_answer_among_them():
    mcq = {**GOOD, "question_type": "multiple_choice", "options": ["Mitochondria", "Ribosomes", "Nucleus", "Membrane"]}
    assert aq.clean_question(mcq, NORM)[0]["options"] == mcq["options"]
    assert aq.clean_question({**mcq, "options": ["Mitochondria", "Ribosomes", "Nucleus"]}, NORM)[1] == "mcq_options_invalid"
    assert aq.clean_question({**mcq, "options": ["Mitochondria", "mitochondria", "Nucleus", "Membrane"]}, NORM)[1] == "mcq_options_invalid"
    assert aq.clean_question({**mcq, "options": ["Golgi", "Ribosomes", "Nucleus", "Membrane"]}, NORM)[1] == "mcq_answer_not_in_options"


def test_splitting_covers_the_notes_and_respects_the_call_limit():
    text = "\n\n".join(f"Paragraph {i} " + "word " * 120 for i in range(60))
    chunks = aq.split_into_chunks(text, 3000, max_chunks=5)
    assert 1 <= len(chunks) <= 5 and all(len(c) <= 12000 for c in chunks)


# ---- the whole generator with a scripted AI -------------------------------------------------

class ScriptedAI:
    """Stands in for the AI provider. `generate`, `verify`, `beyond` are what each kind of request returns."""
    def __init__(self, generate=None, verify=None, beyond=None, fail=False):
        self.generate, self.verify, self.beyond, self.fail, self.calls = generate or [], verify, beyond or [], fail, []

    def __call__(self, instructions, user_input, **kw):
        self.calls.append(instructions[:40])
        if self.fail:
            raise requests.ConnectionError("down")
        if "fact-checker" in instructions:
            return {"results": [{"id": i, "ok": True} for i in range(len(self.beyond))]}
        if "exam reviewer" in instructions:
            return self.verify(user_input) if self.verify else {"results": [{"id": i, "ok": True} for i in range(10)]}
        if "OWN general knowledge" in instructions:
            return {"questions": self.beyond}
        return {"questions": self.generate}


@pytest.fixture()
def ai(app, monkeypatch):
    def install(script):
        monkeypatch.setattr(ai_service, "json_call", script)
        monkeypatch.setattr(ai_service, "enabled", lambda: True)
        return script
    return install


def test_only_checked_questions_come_out(app, ai):
    invented = {**GOOD, "question_text": "What do chloroplasts do in leaves?", "correct_answer": "Make glucose",
                "source_quote": "Chloroplasts convert sunlight into glucose in leaves"}
    ai(ScriptedAI(generate=[GOOD, invented, GOOD]))
    with app.app_context():
        out, stats = aq.generate_ai_questions(NOTES, "Cells", "Biology", max_total=10, extra_n=0)
    assert [c["question_text"] for c in out] == [GOOD["question_text"]]      # invented dropped, duplicate dropped
    assert stats["rejected"]["quote_not_in_notes"] == 1 and stats["rejected"]["duplicate"] == 1
    c = out[0]
    assert c["quality_score"] == 0.9 and c["provenance_type"] == "document_derived"
    assert c["source_excerpt"].startswith("Mitochondria are organelles")


def test_the_second_ai_review_can_veto_a_question(app, ai):
    other = {**GOOD, "question_text": "What do ribosomes build from amino acids?", "correct_answer": "Proteins",
             "source_quote": "Ribosomes build proteins from amino acids by reading messenger RNA"}
    ai(ScriptedAI(generate=[GOOD, other], verify=lambda _t: {"results": [{"id": 0, "ok": True}, {"id": 1, "ok": False}]}))
    with app.app_context():
        out, stats = aq.generate_ai_questions(NOTES, "Cells", "Biology", max_total=10, extra_n=0)
    assert len(out) == 1 and stats["rejected"]["rejected_by_second_ai_review"] == 1


def test_when_the_review_call_fails_questions_are_kept_but_marked_unreviewed(app, ai, monkeypatch):
    script = ScriptedAI(generate=[GOOD])
    def flaky(instructions, user_input, **kw):
        if "exam reviewer" in instructions:
            raise requests.ConnectionError("down")
        return script(instructions, user_input, **kw)
    ai(flaky)
    with app.app_context():
        out, stats = aq.generate_ai_questions(NOTES, "Cells", "Biology", max_total=10, extra_n=0)
    assert out[0]["quality_score"] == 0.6 and "second_ai_review_unavailable" in out[0]["validation"]["issues"]
    assert stats["unverified"] == 1


def test_beyond_notes_questions_are_labelled_and_need_the_review(app, ai):
    beyond = {"question_text": "Which type of cell division produces gametes?", "question_type": "recall",
              "correct_answer": "Meiosis", "difficulty": "Medium", "bloom_level": "remember",
              "explanation": "Meiosis halves the chromosome number."}
    ai(ScriptedAI(generate=[GOOD], beyond=[beyond]))
    with app.app_context():
        out, stats = aq.generate_ai_questions(NOTES, "Cells", "Biology", max_total=10, extra_n=3)
    extra = [c for c in out if c["provenance_type"] == "ai_general_knowledge"]
    assert len(extra) == 1 and stats["beyond_notes"] == 1
    assert extra[0]["source_excerpt"].startswith(aq.BEYOND_NOTES_MARKER)


def test_a_total_ai_failure_raises_instead_of_producing_junk(app, ai):
    ai(ScriptedAI(fail=True))
    with app.app_context(), pytest.raises(aq.AIGenerationError):
        aq.generate_ai_questions(NOTES, "Cells", "Biology", extra_n=0)


def test_the_cap_is_respected(app, ai):
    many = [{**GOOD, "question_text": f"Which organelle number {i} generates ATP through cellular respiration?",
             "correct_answer": f"Mitochondria {i}"} for i in range(12)]
    for m in many:
        m["correct_answer"] = "Mitochondria"
    ai(ScriptedAI(generate=many))
    with app.app_context():
        out, _ = aq.generate_ai_questions(NOTES, "Cells", "Biology", max_total=3, extra_n=0)
    assert len(out) <= 3


# ---- waiting politely when the provider says "slow down" -----------------------------------

class _Resp:
    def __init__(self, code, headers=None):
        self.status_code, self.headers = code, headers or {}


def test_rate_limits_are_waited_out_and_retried(app, monkeypatch):
    sleeps, calls = [], {"n": 0}
    def fake_call(*a, **k):
        calls["n"] += 1
        if calls["n"] < 3:
            raise requests.HTTPError(response=_Resp(429, {"Retry-After": "7"}))
        return '{"ok": true}'
    monkeypatch.setattr(ai_service, "_call", fake_call)
    monkeypatch.setattr(ai_service, "_sleep", sleeps.append)
    with app.app_context():
        assert ai_service.call_with_retry("s", "u") == '{"ok": true}'
    assert calls["n"] == 3 and sleeps == [7, 7]


def test_a_bad_key_is_not_retried(app, monkeypatch):
    calls = {"n": 0}
    def fake_call(*a, **k):
        calls["n"] += 1
        raise requests.HTTPError(response=_Resp(401))
    monkeypatch.setattr(ai_service, "_call", fake_call)
    monkeypatch.setattr(ai_service, "_sleep", lambda s: None)
    with app.app_context(), pytest.raises(requests.HTTPError):
        ai_service.call_with_retry("s", "u")
    assert calls["n"] == 1


def test_session_enrichment_is_trimmed_and_validated(app, monkeypatch):
    monkeypatch.setattr(ai_service, "json_call", lambda *a, **k: {
        "real_life_examples": ["M-Pesa agents act like an organ's transport system"] * 5,
        "extra_facts": ["Fact"], "confidence": 7})
    with app.app_context():
        out = ai_service.session_enrichment("Cells", "Organelles", "notes")
    assert len(out["real_life_examples"]) == 3 and out["confidence"] == 1.0
    monkeypatch.setattr(ai_service, "json_call", lambda *a, **k: {"real_life_examples": [], "extra_facts": []})
    with app.app_context():
        assert ai_service.session_enrichment("Cells", "Organelles", "notes") is None


# ---- the real upload path -------------------------------------------------------------------

def _topic_for(student):
    sem = Semester(user_id=student.id, semester_name="S", start_date=local_today(), end_date=local_today() + dt.timedelta(days=30))
    _db.session.add(sem); _db.session.flush()
    unit = Unit(semester_id=sem.id, unit_name="Biology", difficulty_level="Medium", exam_date=local_today() + dt.timedelta(days=9))
    _db.session.add(unit); _db.session.flush()
    topic = Topic(unit_id=unit.id, topic_name="Cells")
    _db.session.add(topic); _db.session.commit()
    return topic


def test_an_upload_produces_ai_questions_and_labels_beyond_notes_ones(app, client, folders, ai):
    student = make_user(_db, email="ai-up@example.com")
    topic = _topic_for(student)
    beyond = {"question_text": "Which type of cell division produces gametes?", "question_type": "recall",
              "correct_answer": "Meiosis", "difficulty": "Medium", "bloom_level": "remember", "explanation": "Halves chromosomes."}
    good = {**GOOD, "source_quote": "Mitochondria are organelles that generate ATP through cellular respiration"}
    ai(ScriptedAI(generate=[good], beyond=[beyond]))
    resp = client.post(f"/api/topics/{topic.id}/upload", headers=auth_headers(student), content_type="multipart/form-data",
                       data={"file": (io.BytesIO(_docx_bytes()), "cells.docx")})
    assert resp.status_code == 201, resp.get_data(as_text=True)
    rows = Question.query.filter_by(topic_id=topic.id).all()
    assert {r.question_text for r in rows} == {good["question_text"], beyond["question_text"]}
    beyond_row = next(r for r in rows if r.correct_answer == "Meiosis")
    assert beyond_row.source_excerpt.startswith(aq.BEYOND_NOTES_MARKER)
    from app.feature_models import QuestionProvenance
    kinds = {p.question_id: p.provenance_type for p in QuestionProvenance.query.all()}
    assert kinds[beyond_row.id] == "ai_general_knowledge"


def test_without_an_ai_key_the_rule_based_generator_still_works(app, client, folders, monkeypatch):
    monkeypatch.setattr(ai_service, "enabled", lambda: False)
    student = make_user(_db, email="rules-up@example.com")
    topic = _topic_for(student)
    resp = client.post(f"/api/topics/{topic.id}/upload", headers=auth_headers(student), content_type="multipart/form-data",
                       data={"file": (io.BytesIO(_docx_bytes()), "cells.docx")})
    assert resp.status_code == 201


def test_ai_failure_does_not_silently_fall_back_to_rules(app, client, folders, ai):
    student = make_user(_db, email="fail-up@example.com")
    topic = _topic_for(student)
    ai(ScriptedAI(fail=True))
    try:    # in test mode the failed job's error is re-raised here; in the real app it is recorded and retried
        client.post(f"/api/topics/{topic.id}/upload", headers=auth_headers(student), content_type="multipart/form-data",
                    data={"file": (io.BytesIO(_docx_bytes()), "cells.docx")})
    except Exception:
        pass
    assert Question.query.filter_by(topic_id=topic.id).count() == 0
    assert PDFUpload.query.filter_by(topic_id=topic.id).one().status != "Completed"


def test_the_fallback_switch_allows_rule_based_questions(app, client, folders, ai):
    app.config["QUESTION_FALLBACK_TO_RULES"] = True
    student = make_user(_db, email="fb-up@example.com")
    topic = _topic_for(student)
    ai(ScriptedAI(fail=True))
    client.post(f"/api/topics/{topic.id}/upload", headers=auth_headers(student), content_type="multipart/form-data",
                data={"file": (io.BytesIO(_docx_bytes()), "cells.docx")})
    assert PDFUpload.query.filter_by(topic_id=topic.id).one().status == "Completed"


# ---- upload answers at once; processing continues in the background -------------------------

def test_background_mode_answers_with_202_and_starts_the_work(app, client, folders, monkeypatch):
    app.config["PROCESS_UPLOADS_IN_BACKGROUND"] = True
    started = []
    monkeypatch.setattr("app.services.background.start_upload_processing", lambda a, upload_id: started.append(upload_id))
    student = make_user(_db, email="bg-up@example.com")
    topic = _topic_for(student)
    resp = client.post(f"/api/topics/{topic.id}/upload", headers=auth_headers(student), content_type="multipart/form-data",
                       data={"file": (io.BytesIO(_docx_bytes()), "cells.docx")})
    body = resp.get_json()
    assert resp.status_code == 202 and body["processing"] is True
    upload = PDFUpload.query.filter_by(topic_id=topic.id).one()
    assert started == [upload.id] and upload.status == "Processing"


def test_the_background_thread_runs_the_processing_task(app, monkeypatch):
    from app.services import background
    from app import tasks
    ran = []
    monkeypatch.setattr(tasks.process_pdf_upload_task, "apply", lambda args=None, **k: ran.append(args))
    background.start_upload_processing(app, 42).join(timeout=10)
    assert ran == [[42]]


# ---- a wrong model/key/address stops the job at once, with a clear message --------------------------

@pytest.mark.parametrize("code,words", [(404, "AI_MODEL and AI_BASE_URL"), (401, "AI_API_KEY"), (403, "AI_MODEL")])
def test_configuration_errors_stop_at_once_and_say_what_to_check(app, ai, code, words):
    calls = {"n": 0}
    def refuse(*a, **k):
        calls["n"] += 1
        raise requests.HTTPError(response=_Resp(code))
    ai(refuse)
    with app.app_context(), pytest.raises(aq.AIConfigurationError) as info:
        aq.generate_ai_questions(NOTES * 30, "Cells", "Biology", extra_n=0)
    assert calls["n"] == 1 and words in str(info.value) and info.value.permanent is True


def test_a_rate_limit_is_not_a_configuration_error(app, ai):
    def slow(*a, **k):
        raise requests.HTTPError(response=_Resp(429))
    ai(slow)
    with app.app_context(), pytest.raises(aq.AIGenerationError) as info:
        aq.generate_ai_questions(NOTES, "Cells", "Biology", extra_n=0)
    assert not isinstance(info.value, aq.AIConfigurationError)


def test_upload_with_a_wrong_model_fails_once_without_retrying(app, client, folders, ai):
    student = make_user(_db, email="cfg-up@example.com")
    topic = _topic_for(student)
    calls = {"n": 0}
    def not_found(*a, **k):
        calls["n"] += 1
        raise requests.HTTPError(response=_Resp(404))
    ai(not_found)
    resp = client.post(f"/api/topics/{topic.id}/upload", headers=auth_headers(student), content_type="multipart/form-data",
                       data={"file": (io.BytesIO(_docx_bytes()), "cells.docx")})
    assert resp.status_code == 201 and resp.get_json()["questions_generated"] == 0
    upload = PDFUpload.query.filter_by(topic_id=topic.id).one()
    assert upload.status == "Failed" and calls["n"] == 1
    assert Question.query.filter_by(topic_id=topic.id).count() == 0
    from app.models import Notification
    assert any("AI service is not set up correctly" in n.message for n in Notification.query.filter_by(user_id=student.id))

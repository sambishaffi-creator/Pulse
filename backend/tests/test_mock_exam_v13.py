"""Mock exams, blueprint evidence, readiness weighting, what-if and copilot retrieval."""
import datetime as dt
import random
import pytest

from app.extensions import db
from app.models import Question, Semester, Topic, Unit, User, Role, Subscription
from app.feature_models import (EvidenceEvent, LearnerState, MockExamAttempt, QuestionProvenance, MockExam,
                                SourceFragment)
from app.utils.auth_utils import hash_password
from app.utils.time_utils import utcnow, local_today
from app.services import mock_exam_service as svc


@pytest.fixture()
def world(app):
    user = User(name="Exam Taker", email="exam@t.io", password_hash=hash_password("Passw0rd1"), role=Role.STUDENT, email_verified=True)
    db.session.add(user); db.session.flush()
    sem = Semester(user_id=user.id, semester_name="S", start_date=local_today(), end_date=local_today() + dt.timedelta(days=90))
    db.session.add(sem); db.session.flush()
    unit = Unit(semester_id=sem.id, unit_name="Maths", difficulty_level="Medium", exam_date=local_today() + dt.timedelta(days=20))
    db.session.add(unit); db.session.flush()
    topics = []
    for name in ("Algebra", "Calculus", "Stats"):
        t = Topic(unit_id=unit.id, topic_name=name); db.session.add(t); db.session.flush(); topics.append(t)
        for i in range(8):
            db.session.add(Question(topic_id=t.id, question_text=f"{name} question {i}?", question_type="definition",
                                    correct_answer=f"{name} answer {i} photosynthesis chlorophyll", difficulty_level="Medium"))
        db.session.add(Question(topic_id=t.id, question_text=f"{name} mcq", question_type="multiple_choice", correct_answer="Beta",
                                options=["Alpha", "Beta", "Gamma", "Delta"], difficulty_level="Easy"))
    db.session.commit()
    c = app.test_client()
    assert c.post("/api/auth/login", json={"email": "exam@t.io", "password": "Passw0rd1"}).status_code == 200
    return {"c": c, "user": user, "unit": unit, "topics": topics}


def H(c):
    return {"X-CSRF-Token": c.get_cookie("sp_csrf").value}


def make_exam(w, **body):
    r = w["c"].post("/api/v13/mock-exams", json={"unit_id": w["unit"].id, **body}, headers=H(w["c"]))
    return r


def test_exam_questions_endpoint_hides_answers(app, world):
    exam = make_exam(world, count=6).get_json()
    att = world["c"].post(f"/api/v13/mock-exams/{exam['id']}/attempt", headers=H(world["c"]))
    assert att.status_code == 201
    body = att.get_json()
    assert len(body["questions"]) == 6 and body["remaining_seconds"] > 0
    text = str(body)
    assert "correct_answer" not in text and "photosynthesis" not in text      # answers never sent before submit


def test_personalized_exam_covers_every_topic_and_favours_weak_ones(app, world):
    strong, weak, mid = world["topics"]
    for t, m in ((strong, 95), (weak, 10), (mid, 60)):
        db.session.add(LearnerState(user_id=world["user"].id, topic_id=t.id, mastery_estimate=m)); 
    db.session.commit()
    picked = svc.select_questions(world["user"].id, world["unit"].id, "personalized", 12, random.Random(1))
    per = {t.id: sum(1 for q in picked if q.topic_id == t.id) for t in world["topics"]}
    assert all(n >= 1 for n in per.values())
    assert per[weak.id] > per[strong.id]
    adaptive = svc.select_questions(world["user"].id, world["unit"].id, "adaptive", 12, random.Random(1))
    assert sum(1 for q in adaptive if q.topic_id == weak.id) >= per[weak.id]


def test_question_order_is_shuffled_not_insertion_order(app, world):
    ids = [q.id for q in svc.select_questions(world["user"].id, world["unit"].id, "personalized", 20, random.Random(7))]
    assert ids != sorted(ids)


def test_authentic_only_uses_only_authentic_and_errors_when_none(app, world):
    r = make_exam(world, mode="authentic-only")
    assert r.status_code == 400 and "past-paper" in r.get_json()["error"]
    q = Question.query.first()
    db.session.add(QuestionProvenance(question_id=q.id, provenance_type="PAST_PAPER", authenticity="AUTHENTIC"))
    db.session.commit()
    ok = make_exam(world, mode="authentic-only", count=5)
    assert ok.status_code == 201 and ok.get_json()["question_ids"] == [q.id]


def test_submit_grades_fuzzily_and_feeds_learner_model(app, world):
    exam = make_exam(world, count=100).get_json()
    c = world["c"]
    att = c.post(f"/api/v13/mock-exams/{exam['id']}/attempt", headers=H(c)).get_json()
    qs = Question.query.filter(Question.id.in_(exam["question_ids"])).all()
    answers = {}
    for q in qs:
        if q.question_type == "multiple_choice":
            answers[str(q.id)] = "B"                         # letter form of the right option
        else:
            answers[str(q.id)] = "answer " + q.correct_answer.split(" answer ")[1].replace("photosynthesis chlorophyll", "photosynthesis chlorophyll")
    assert c.patch(f"/api/v13/mock-exams/attempts/{att['attempt_id']}", json={"answers": answers}, headers=H(c)).status_code == 200
    res = c.post(f"/api/v13/mock-exams/attempts/{att['attempt_id']}/submit", json={}, headers=H(c)).get_json()
    mcq_ok = sum(1 for r in res["results"] if r["question_id"] in {q.id for q in qs if q.question_type == "multiple_choice"} and r["is_correct"])
    assert mcq_ok == 3                                          # "B" resolved to the "Beta" option
    assert res["score"] > 0 and res["timed_out"] is False
    assert EvidenceEvent.query.filter_by(user_id=world["user"].id, event_type="mock_exam_result").count() == 3
    assert LearnerState.query.filter_by(user_id=world["user"].id).count() == 3
    again = c.post(f"/api/v13/mock-exams/attempts/{att['attempt_id']}/submit", json={}, headers=H(c))
    assert again.status_code == 404                              # cannot be graded twice


def test_time_limit_is_enforced(app, world):
    exam = make_exam(world, count=5, duration_minutes=5).get_json()
    c = world["c"]
    att = c.post(f"/api/v13/mock-exams/{exam['id']}/attempt", headers=H(c)).get_json()
    qid = str(exam["question_ids"][0])
    assert c.patch(f"/api/v13/mock-exams/attempts/{att['attempt_id']}", json={"answers": {qid: "early answer"}}, headers=H(c)).status_code == 200
    attempt = db.session.get(MockExamAttempt, att["attempt_id"])
    attempt.started_at = utcnow() - dt.timedelta(minutes=10)      # 5-minute exam started 10 minutes ago
    db.session.commit()
    late = c.patch(f"/api/v13/mock-exams/attempts/{att['attempt_id']}", json={"answers": {qid: "late answer"}}, headers=H(c))
    assert late.status_code == 409 and late.get_json()["expired"] is True
    res = c.post(f"/api/v13/mock-exams/attempts/{att['attempt_id']}/submit", json={"answers": {qid: "sneaky answer"}}, headers=H(c)).get_json()
    assert res["timed_out"] is True
    row = next(r for r in res["results"] if str(r["question_id"]) == qid)
    assert row["student_answer"] == "early answer"                 # late edits and late submit-body answers ignored
    assert db.session.get(MockExamAttempt, att["attempt_id"]).status == "expired"


def test_answers_for_foreign_questions_are_rejected(app, world):
    exam = make_exam(world, count=3).get_json()
    c = world["c"]
    att = c.post(f"/api/v13/mock-exams/{exam['id']}/attempt", headers=H(c)).get_json()
    r = c.patch(f"/api/v13/mock-exams/attempts/{att['attempt_id']}", json={"answers": {"999999": "x"}}, headers=H(c))
    assert r.status_code == 400
    assert c.patch(f"/api/v13/mock-exams/attempts/{att['attempt_id']}", json={"answers": {str(exam['question_ids'][0]): {"a": 1}}}, headers=H(c)).status_code == 400


def test_starting_again_resumes_the_open_attempt(app, world):
    exam = make_exam(world, count=3).get_json()
    c = world["c"]
    first = c.post(f"/api/v13/mock-exams/{exam['id']}/attempt", headers=H(c))
    second = c.post(f"/api/v13/mock-exams/{exam['id']}/attempt", headers=H(c))
    assert first.status_code == 201 and second.status_code == 200
    assert first.get_json()["attempt_id"] == second.get_json()["attempt_id"]
    assert MockExamAttempt.query.count() == 1


def test_other_users_cannot_touch_my_attempt(app, world):
    exam = make_exam(world, count=3).get_json()
    att = world["c"].post(f"/api/v13/mock-exams/{exam['id']}/attempt", headers=H(world["c"])).get_json()
    other = User(name="Other", email="other-exam@t.io", password_hash=hash_password("Passw0rd1"), role=Role.STUDENT, email_verified=True)
    db.session.add(other); db.session.commit()
    c2 = app.test_client(); c2.post("/api/auth/login", json={"email": "other-exam@t.io", "password": "Passw0rd1"})
    for method, url in (("GET", f"/api/v13/mock-exams/attempts/{att['attempt_id']}"),
                        ("PATCH", f"/api/v13/mock-exams/attempts/{att['attempt_id']}"),
                        ("POST", f"/api/v13/mock-exams/attempts/{att['attempt_id']}/submit")):
        assert c2.open(url, method=method, json={"answers": {}}, headers=H(c2)).status_code == 404


def test_blueprint_confidence_counts_only_authentic_questions(app, world):
    from app.services.v13_engine import build_exam_blueprint
    bp = build_exam_blueprint(world["unit"].id, commit=False)
    assert bp.confidence == 0.0 and any("past-paper" in x for x in bp.limitations)
    for q in Question.query.limit(15).all():
        db.session.add(QuestionProvenance(question_id=q.id, provenance_type="PAST_PAPER", authenticity="AUTHENTIC"))
    db.session.commit()
    bp2 = build_exam_blueprint(world["unit"].id, commit=False)
    assert bp2.confidence == 0.5 and bp2.observed_evidence["authentic_question_count"] == 15


def test_readiness_weights_topics_equally(app, world):
    from app.services.v13_engine import compute_readiness
    from app.feature_models import Concept
    a, b, c3 = world["topics"]
    for i in range(40):                                   # a topic stuffed with concepts must not dominate
        db.session.add(Concept(topic_id=a.id, concept_key=f"k{i}", title=f"k{i}"))
    for t, m in ((a, 100), (b, 0), (c3, 0)):       # the learner state is derived from topic mastery with no quiz history
        t.mastery_score = m
    db.session.commit()
    snap = compute_readiness(world["user"].id, world["unit"].id, commit=False)
    assert round(float(snap.readiness_score), 1) == 33.3   # one of three topics mastered -> a third, whatever its concept count


def test_what_if_has_diminishing_returns_and_target_search(app, world):
    from app.services import learning_core as lc
    base = [20.0, 50.0, 80.0]
    rate = lc.estimate_learning_rate([])          # no history -> prior learning speed
    proj = lambda m: lc.project_readiness(base, m, rate, 1.0)["expected"]
    small, big, huge = proj(60), proj(600), proj(6000)
    assert sum(base) / 3 < small < big < huge < 100
    assert (big - small) / 540 < (small - sum(base) / 3) / 60        # each extra minute is worth less
    per_topic = lc.project_readiness(base, 300, rate, 1.0)["per_topic"]
    gaps_closed = [p - b for p, b in zip(per_topic, base)]
    assert gaps_closed[0] > gaps_closed[2]                           # the weakest topic gains the most
    assert lc.minutes_needed(base, 80, rate, 1.0) > lc.minutes_needed(base, 60, rate, 1.0) > 0


def test_copilot_uses_only_relevant_fragments_and_reports_real_confidence(app, world, monkeypatch):
    from app.services import ai_service
    from app.services.v13_engine import grounded_copilot
    from app.models import DocumentUpload
    t = world["topics"][0]
    up = DocumentUpload(topic_id=t.id, file_name="n.pdf", stored_path="x", status="Completed")
    db.session.add(up); db.session.flush()
    for i, text in enumerate(["Mitochondria produce ATP through cellular respiration.", "The French revolution began in 1789."]):
        db.session.add(SourceFragment(document_id=up.id, ordinal=i, text_hash=f"h{i}", text=text))
    db.session.commit()
    seen = {}
    monkeypatch.setattr(ai_service, "enabled", lambda: True)
    monkeypatch.setattr(ai_service, "tutor", lambda q, m, ctx: seen.setdefault("ctx", ctx) and "ATP is made in mitochondria.")
    hit = grounded_copilot(world["user"].id, "How do mitochondria produce ATP?", topic_id=t.id)
    assert hit["grounded"] and 0.25 < hit["confidence"] <= 0.9
    assert "French revolution" not in seen["ctx"] and "Mitochondria" in seen["ctx"]      # irrelevant text never reaches the model
    miss = grounded_copilot(world["user"].id, "Explain quantum chromodynamics gluons", topic_id=t.id)
    assert miss["grounded"] is False and miss["confidence"] == 0.0


def test_quiz_session_expires_after_six_hours(app, world):
    from app.models import QuizSession
    t = world["topics"][0]
    c = world["c"]
    for i in range(3):
        db.session.add(Question(topic_id=t.id, question_text=f"extra {i}?", question_type="definition",
                                correct_answer="extra answer", difficulty_level="Medium"))
    db.session.commit()
    start = c.get(f"/api/quiz/topics/{t.id}/start")
    assert start.status_code == 200, start.get_json()
    sid = start.get_json().get("quiz_session_id") or start.get_json().get("session_id")
    s = db.session.get(QuizSession, sid)
    s.session_date = utcnow() - dt.timedelta(hours=7); s.quiz_started_at = utcnow() - dt.timedelta(hours=7)
    db.session.commit()
    qid = s.question_ids[0]
    r = c.post(f"/api/quiz/topics/{t.id}/submit", json={"quiz_session_id": sid, "answers": [{"question_id": q, "answer": "x"} for q in s.question_ids]}, headers=H(c))
    assert r.status_code == 400 and "expired" in r.get_json()["error"]


def test_retrieval_handles_word_forms_and_prefers_rare_terms(app):
    from app.services.v13_engine import rank_fragments, _stem
    assert _stem("producing") == _stem("produces") == _stem("produced") == _stem("production") == "produc"
    class F:                                        # minimal fragment stand-in
        def __init__(self, i, text): self.id, self.text = i, text
    frags = [F(1, "Cells produce energy. The cell is the basic unit of life and cells divide."),
             F(2, "Mitochondria are organelles that are the site of ATP production through respiration."),
             F(3, "The French revolution began in 1789 and changed the cell structure of society.")]
    top = rank_fragments("How is ATP produced in mitochondria?", frags)
    assert top[0][2].id == 2 and top[0][1] == 1.0            # all key terms found, via 'production' ~ 'produced'
    assert all(f.id != 3 for _, _, f in top[:1])
    assert rank_fragments("Explain quantum chromodynamics", frags) == []
    # a rare, specific term should outrank a passage that merely repeats a common one
    top = rank_fragments("cell ATP", frags)
    assert top[0][2].id == 2


def test_close_written_answers_are_flagged_as_approximate(app, world):
    q = Question.query.filter_by(question_type="definition").first()
    exact = svc.grade_question(q, q.correct_answer)
    assert exact["is_correct"] and not exact["uncertain"]
    partial = svc.grade_question(q, "answer " + q.correct_answer.split()[1] + " photosynthesis")      # some of the key terms
    wrong = svc.grade_question(q, "completely unrelated words about football")
    assert not wrong["is_correct"] and not wrong["uncertain"]
    from app.services.fuzzy_grader import BORDERLINE_HIGH, BORDERLINE_LOW
    assert partial["uncertain"] == (BORDERLINE_LOW <= partial["confidence"] < BORDERLINE_HIGH)
    mcq = Question.query.filter_by(question_type="multiple_choice").first()
    assert svc.grade_question(mcq, "Beta")["uncertain"] is False


def test_objectives_can_be_edited_and_deleted_only_by_their_owner(app, world):
    c = world["c"]; uid = world["unit"].id
    made = c.post(f"/api/v13/objectives/{uid}", json={"title": "Solve quadratics"}, headers=H(c))
    assert made.status_code == 201 and made.get_json()["status"] == "UNVERIFIED"
    oid = made.get_json()["id"]
    assert c.patch(f"/api/v13/objectives/item/{oid}", json={"status": "achieved"}, headers=H(c)).get_json()["status"] == "ACHIEVED"
    assert c.patch(f"/api/v13/objectives/item/{oid}", json={"status": "nonsense"}, headers=H(c)).status_code == 400
    assert c.patch(f"/api/v13/objectives/item/{oid}", json={"title": "  "}, headers=H(c)).status_code == 400
    assert c.post(f"/api/v13/objectives/{uid}", json={"title": "x", "status": "bogus"}, headers=H(c)).status_code == 400
    other = User(name="Other", email="obj-other@t.io", password_hash=hash_password("Passw0rd1"), role=Role.STUDENT, email_verified=True)
    db.session.add(other); db.session.commit()
    c2 = app.test_client(); c2.post("/api/auth/login", json={"email": "obj-other@t.io", "password": "Passw0rd1"})
    assert c2.patch(f"/api/v13/objectives/item/{oid}", json={"status": "DROPPED"}, headers=H(c2)).status_code == 404
    assert c2.delete(f"/api/v13/objectives/item/{oid}", headers=H(c2)).status_code == 404
    assert c.delete(f"/api/v13/objectives/item/{oid}", headers=H(c)).status_code == 200
    assert c.get(f"/api/v13/objectives/{uid}").get_json()["objectives"] == []


def test_questions_from_a_past_paper_the_student_submitted_count_as_past_paper_material(app, world):
    from app.services.v13_engine import build_exam_blueprint
    q = Question.query.first()
    db.session.add(QuestionProvenance(question_id=q.id, provenance_type="past_paper_derived", authenticity="STUDENT_SUBMITTED"))
    db.session.commit()
    ok = make_exam(world, mode="authentic-only", count=5)
    assert ok.status_code == 201 and ok.get_json()["question_ids"] == [q.id]
    bp = build_exam_blueprint(world["unit"].id)
    assert 0 < bp.confidence < 1 / 30 + 0.01                       # half weight: 0.5 of a question out of 30
    assert any("you submitted" in text for text in bp.limitations)  # and it says plainly that they are not verified

"""AI-OFF SUITE.

The supervisor's architectural question: "If Gemini becomes unavailable tomorrow, what core learning
functions would StudyPulse still perform?"  This file is the executable answer.

Every test here runs with AI unconfigured AND with a network tripwire: any attempt to reach an
external service (an AI provider, an embeddings API, anything) fails the test immediately.  The whole
learning loop - notes -> questions -> quiz -> grading -> mastery -> priorities -> timetable ->
readiness -> risk -> mock exam - must work on StudyPulse's own logic alone.
"""
import datetime as dt
import socket

import pytest
import requests

from app.extensions import db
from app.feature_models import LearnerState, PriorityDecision, ReadinessSnapshot
from app.models import (AvailabilityWindow, DocumentUpload, Question, QuizSession, Role, ScheduleEntry, Semester,
                        Subscription, SubscriptionPlan, Topic, Unit, User)
from app.services import ai_service, learning_core as lc
from app.utils.auth_utils import hash_password
from app.utils.time_utils import local_today

NOTES = (
    "A database is an organised collection of structured data stored electronically. "
    "A primary key is a column that uniquely identifies every row in a table. "
    "A foreign key is a column that refers to the primary key of another table. "
    "Normalisation is the process of organising data to reduce redundancy and improve integrity. "
    "An index is a data structure that speeds up the retrieval of rows from a table. "
    "A transaction is a sequence of operations that is treated as a single unit of work. "
    "Atomicity means that a transaction either completes entirely or has no effect at all. "
    "A schema is the logical structure that defines the tables, columns and relationships in a database. "
    "A query is a request for data or information from a database. "
    "Concurrency control is the management of simultaneous operations on a database without conflicts. "
)


@pytest.fixture()
def no_network(monkeypatch):
    """Tripwire: nothing may leave the process."""
    def boom(*a, **k):
        raise AssertionError("AI-off suite attempted a network call")
    monkeypatch.setattr(requests.sessions.Session, "request", boom)
    monkeypatch.setattr(socket, "create_connection", boom)
    assert not ai_service.enabled()
    return True


@pytest.fixture()
def student(app, no_network):
    user = User(name="Offline", email="off@t.io", password_hash=hash_password("Passw0rd1"), role=Role.STUDENT, email_verified=True)
    db.session.add(user); db.session.flush()
    sem = Semester(user_id=user.id, semester_name="S", start_date=local_today(), end_date=local_today() + dt.timedelta(days=60))
    db.session.add(sem); db.session.flush()
    unit = Unit(semester_id=sem.id, unit_name="Database Management", difficulty_level="Medium", exam_date=local_today() + dt.timedelta(days=12))
    db.session.add(unit); db.session.flush()
    t1 = Topic(unit_id=unit.id, topic_name="Keys and Normalisation")
    t2 = Topic(unit_id=unit.id, topic_name="Transactions")
    db.session.add_all([t1, t2]); db.session.flush()
    plan = SubscriptionPlan(name="P", price_kes=1, duration_days=30, is_active=True); db.session.add(plan); db.session.flush()
    db.session.add(Subscription(user_id=user.id, plan_id=plan.id, status="active", starts_at=dt.datetime.utcnow(),
                                expires_at=dt.datetime.utcnow() + dt.timedelta(days=30)))
    for d in range(7):
        db.session.add(AvailabilityWindow(user_id=user.id, day_of_week=d, start_time=dt.time(18), end_time=dt.time(21)))
    db.session.commit()
    return {"user": user, "unit": unit, "topics": [t1, t2]}


def _load_questions(topic):
    from app.services.question_engine import generate_questions
    made = generate_questions(NOTES, max_questions=12)
    for q in made:
        db.session.add(Question(topic_id=topic.id, question_text=q["question_text"], question_type=q["question_type"],
                                correct_answer=q["correct_answer"], quality_score=q["quality_score"],
                                source_hash=q.get("source_hash"), difficulty_level=q.get("difficulty_level") or "Medium"))
    db.session.commit()
    return made


def _client(app):
    c = app.test_client()
    assert c.post("/api/auth/login", json={"email": "off@t.io", "password": "Passw0rd1"}).status_code == 200
    return c, {"X-CSRF-Token": c.get_cookie("sp_csrf").value}


def test_questions_are_written_without_ai(app, student):
    made = _load_questions(student["topics"][0])
    assert len(made) >= 6 and all(q["correct_answer"] for q in made)


def test_quiz_grading_and_mastery_work_without_ai(app, student):
    topic = student["topics"][0]
    _load_questions(topic)
    c, h = _client(app)
    start = c.get(f"/api/quiz/topics/{topic.id}/start").get_json()
    sid = start.get("quiz_session_id") or start.get("session_id")
    qids = db.session.get(QuizSession, sid).question_ids
    qs = {q.id: q for q in Question.query.filter(Question.id.in_(qids))}
    answers = [{"question_id": qid, "answer": qs[qid].correct_answer if i % 2 == 0 else "no idea"} for i, qid in enumerate(qids)]
    res = c.post(f"/api/quiz/topics/{topic.id}/submit", json={"quiz_session_id": sid, "answers": answers}, headers=h)
    assert res.status_code == 200, res.get_json()
    body = res.get_json()
    assert 20 <= body["score"] <= 80                                   # fuzzy grader gave partial credit with no judge
    state = LearnerState.query.filter_by(user_id=student["user"].id, topic_id=topic.id).first()
    db.session.refresh(topic)
    assert state.mastery_detail["algorithm"] == "DWRM+RAM" and float(topic.mastery_score) == pytest.approx(state.mastery_estimate)
    # the quiz also regenerated the timetable, with explanations, still offline
    entries = ScheduleEntry.query.filter_by(user_id=student["user"].id, status="Pending").all()
    assert entries and all(e.scheduling_rationale for e in entries)


def test_priorities_readiness_whatif_and_risk_work_without_ai(app, student):
    from app.services.decision_engine import recompute_priorities
    from app.services.v13_engine import compute_readiness, readiness_projection
    from app.routes.intelligence import _risk_full
    user, unit = student["user"], student["unit"]
    for t in student["topics"]:
        db.session.add(QuizSession(topic_id=t.id, user_id=user.id, score=35, question_ids=[]))
    db.session.commit()
    prios = recompute_priorities(user)
    assert prios and all(0 <= p["score"] <= 100 for p in prios)
    snap = compute_readiness(user.id, unit.id)
    assert 0 <= snap.readiness_score <= 100 and snap.evidence["algorithm"] == "DWRM+RAM"
    proj = readiness_projection(user.id, unit.id, 300, 70)
    assert proj["range"]["low"] <= proj["projected"] <= proj["range"]["high"]
    risk = _risk_full(user, unit)
    assert risk["algorithm"] == "MSRI" and risk["level"] in ("low", "moderate", "high")


def test_mock_exam_runs_and_is_graded_without_ai(app, student):
    from app.feature_models import MockExamAttempt
    from app.services import mock_exam_service as svc
    topic = student["topics"][0]
    _load_questions(topic)
    exam = svc.create_mock_exam(student["user"].id, student["unit"].id, "personalized", 30, 8)
    answers = {str(q.id): q.correct_answer for q in Question.query.filter(Question.id.in_(exam.question_ids))}
    att = MockExamAttempt(mock_exam_id=exam.id, user_id=student["user"].id, answers=answers)
    db.session.add(att); db.session.commit()
    out = svc.finalize_attempt(att, exam)
    assert out["score"] >= 80


def test_ai_features_decline_honestly_instead_of_inventing_answers(app, student):
    from app.services.v13_engine import grounded_copilot
    up = DocumentUpload(topic_id=student["topics"][0].id, file_name="n.txt", stored_path="x", status="Completed")
    db.session.add(up); db.session.flush()
    from app.feature_models import SourceFragment
    db.session.add(SourceFragment(document_id=up.id, ordinal=0, text_hash="h", text="A primary key uniquely identifies every row in a table."))
    db.session.commit()
    out = grounded_copilot(student["user"].id, "What does a primary key identify?", topic_id=student["topics"][0].id)
    assert "not configured" in out["response"].lower() and out["confidence"] == 0.0     # no hallucinated answer


def test_the_network_tripwire_really_trips(no_network):
    """Guard the guard: if this passes silently the whole suite would prove nothing."""
    with pytest.raises(AssertionError, match="network call"):
        requests.get("https://example.com")


def test_learning_core_only_imports_the_standard_library_math():
    """Layer 1 must stay pure: no AI service, HTTP library, web framework or database."""
    import ast
    import inspect
    tree = ast.parse(inspect.getsource(lc))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {n.name.split(".")[0] for n in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[0])
    assert imported <= {"math", "statistics"}, imported

"""Layer-1 algorithms wired into the application: one mastery number, explained timetable slots,
a personalised readiness band and a per-unit risk index.  No AI is involved anywhere here."""
from datetime import time, timedelta

import pytest

from app.feature_models import LearnerState
from app.models import AvailabilityWindow, Question, QuizSession, Response, ScheduleEntry, Topic
from app.services import v13_engine
from app.utils.time_utils import local_today, utcnow
from tests.conftest import auth_headers
from tests.test_intelligence import build_academic


def quiz(db, user, topic, score, days_ago, outcomes):
    """outcomes: list of (difficulty, is_correct)."""
    qs = []
    for i, (diff, ok) in enumerate(outcomes):
        q = Question(topic_id=topic.id, question_text=f"Q{i} {days_ago}?", question_type="recall", correct_answer="a", difficulty_level=diff)
        db.session.add(q); qs.append((q, ok))
    db.session.flush()
    s = QuizSession(topic_id=topic.id, user_id=user.id, session_date=utcnow() - timedelta(days=days_ago), score=score,
                    question_ids=[q.id for q, _ in qs])
    db.session.add(s); db.session.flush()
    for q, ok in qs:
        db.session.add(Response(quiz_session_id=s.id, question_id=q.id, student_answer="a", is_correct=ok, match_confidence=1.0 if ok else 0.0))
    db.session.commit()
    return s


def test_there_is_one_mastery_number_everywhere(app, db, student_user):
    unit, (topic,) = build_academic(db, student_user, mastery=0)
    quiz(db, student_user, topic, 80, 1, [("Medium", True)] * 4 + [("Medium", False)])
    state = v13_engine.update_learner_state(student_user.id, topic.id)
    db.session.refresh(topic)
    assert float(topic.mastery_score) == pytest.approx(state.mastery_estimate)     # the legacy field mirrors the estimate
    assert state.mastery_detail["algorithm"] == "DWRM+RAM" and state.mastery_detail["n"] == 1


def test_difficulty_changes_mastery_even_when_the_raw_score_is_identical(app, db, student_user):
    _, (a, b) = build_academic(db, student_user, topics=("Easy-right", "Hard-right"), mastery=0)
    quiz(db, student_user, a, 50, 0, [("High", False), ("High", False), ("Low", True), ("Low", True)])
    quiz(db, student_user, b, 50, 0, [("High", True), ("High", True), ("Low", False), ("Low", False)])
    ma = v13_engine.update_learner_state(student_user.id, a.id).mastery_estimate
    mb = v13_engine.update_learner_state(student_user.id, b.id).mastery_estimate
    assert mb > ma


def test_forgetting_lowers_stored_mastery_over_time(app, db, student_user):
    _, (t,) = build_academic(db, student_user, mastery=0)
    quiz(db, student_user, t, 80, 0, [("Medium", True)] * 8)
    fresh = v13_engine.update_learner_state(student_user.id, t.id).mastery_estimate
    QuizSession.query.update({"session_date": utcnow() - timedelta(days=45)})
    db.session.commit()
    stale = v13_engine.update_learner_state(student_user.id, t.id).mastery_estimate
    assert stale < fresh - 8


def test_timetable_slots_carry_a_why_this_time_record(app, db, student_user):
    unit, (weak, weaker) = build_academic(db, student_user, topics=("Systems Analysis", "Databases"), exam_in_days=20, mastery=0)
    quiz(db, student_user, weak, 30, 1, [("Medium", True)] * 3 + [("Medium", False)] * 7)
    quiz(db, student_user, weaker, 5, 1, [("Medium", True)] * 1 + [("Medium", False)] * 19)
    for d in range(7):
        db.session.add(AvailabilityWindow(user_id=student_user.id, day_of_week=d, start_time=time(8), end_time=time(12)))
    db.session.commit()
    from app.routes.schedule import regenerate_schedule_for_user
    assert regenerate_schedule_for_user(student_user) > 0
    entries = ScheduleEntry.query.filter_by(user_id=student_user.id).all()
    assert entries and all(e.scheduling_rationale and e.scheduling_rationale["text"] for e in entries)
    minutes = {}
    for e in entries:
        minutes[e.topic_id] = minutes.get(e.topic_id, 0) + e.duration_minutes
    assert minutes[weaker.id] > minutes[weak.id]                     # 5% mastery now gets more time than 30%
    r = next(e for e in entries if e.topic_id == weaker.id).scheduling_rationale
    assert r["gap_weight"] > 1.4 and "gap weight" in r["text"] and r["algorithm"] == "MFUI x GPDW"
    assert entries[0].as_dict()["why_this_time"]


def test_what_if_endpoint_returns_a_range_and_a_personal_learning_rate(client, app, db, student_user):
    unit, (t,) = build_academic(db, student_user, mastery=0, exam_in_days=30)
    quiz(db, student_user, t, 30, 6, [("Medium", True)] * 3 + [("Medium", False)] * 7)
    db.session.add(ScheduleEntry(user_id=student_user.id, topic_id=t.id, scheduled_date=local_today() - timedelta(days=3),
                                 duration_minutes=120, status="Completed"))
    db.session.commit()
    quiz(db, student_user, t, 55, 0, [("Medium", True)] * 5 + [("Medium", False)] * 5)
    body = client.get(f"/api/v13/readiness/{unit.id}/what-if?extra_minutes=240&target_score=70", headers=auth_headers(student_user)).get_json()
    assert body["range"]["low"] <= body["projected"] <= body["range"]["high"]
    assert body["learning_rate"]["personalised"] and body["learning_rate"]["observations"] == 1
    assert body["no_study_forecast"] is not None and body["model"].startswith("LR-SGP")
    base = client.get(f"/api/v13/readiness/{unit.id}", headers=auth_headers(student_user)).get_json()
    assert base["evidence"]["range"]["low"] <= base["readiness_score"] <= base["evidence"]["range"]["high"]


def test_risk_endpoint_exposes_the_factor_breakdown_per_unit(client, app, db, student_user):
    unit, (t,) = build_academic(db, student_user, mastery=25, exam_in_days=4)
    for _ in range(4):
        db.session.add(ScheduleEntry(user_id=student_user.id, topic_id=t.id, scheduled_date=local_today() - timedelta(days=1),
                                     duration_minutes=45, status="Missed"))
    db.session.commit()
    row = client.get("/api/intelligence/risk", headers=auth_headers(student_user)).get_json()["risk"][0]
    assert row["level"] == "high" and row["algorithm"] == "MSRI"
    assert row["factors"]["engagement"] > 0 and any("missed" in r for r in row["reasons"])


def test_missed_sessions_are_counted_per_unit_not_per_student(client, app, db, student_user):
    ua, (ta,) = build_academic(db, student_user, mastery=60, exam_in_days=20, unit_name="A")
    ub, (tb,) = build_academic(db, student_user, mastery=60, exam_in_days=20, unit_name="B")
    for _ in range(5):
        db.session.add(ScheduleEntry(user_id=student_user.id, topic_id=ta.id, scheduled_date=local_today() - timedelta(days=1),
                                     duration_minutes=45, status="Missed"))
    db.session.commit()
    rows = {r["unit_name"]: r for r in client.get("/api/intelligence/risk", headers=auth_headers(student_user)).get_json()["risk"]}
    assert rows["A"]["factors"]["engagement"] > rows["B"]["factors"]["engagement"]

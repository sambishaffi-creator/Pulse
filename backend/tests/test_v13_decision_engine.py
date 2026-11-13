import pytest
from app.utils.time_utils import local_today
from datetime import date, timedelta

from app.feature_models import EvidenceEvent, PriorityDecision
from app.models import Semester, Topic, Unit, User
from app.services.decision_engine import compute_topic_priority, _level


def test_priority_levels_are_ordered_and_distinct():
    assert [_level(x) for x in (95, 75, 55, 30, 15, 5)] == [
        "URGENT", "HIGH", "MEDIUM", "LOW", "MAINTAIN", "DEFERRED"
    ]


def test_priority_is_not_mastery_and_persists(app, db):
    with app.app_context():
        user = User(name="V13", email="v13@example.com", password_hash="x", email_verified=True)
        db.session.add(user)
        db.session.flush()
        semester = Semester(user_id=user.id, semester_name="V13", start_date=local_today(), end_date=local_today()+timedelta(days=90))
        db.session.add(semester)
        db.session.flush()
        unit = Unit(semester_id=semester.id, unit_name="Decision Systems", exam_date=local_today()+timedelta(days=3), difficulty_level="High")
        db.session.add(unit)
        db.session.flush()
        topic = Topic(unit_id=unit.id, topic_name="Evidence", mastery_score=80)
        db.session.add(topic)
        db.session.commit()

        result = compute_topic_priority(user, topic, persist=True)
        db.session.commit()
        assert result["score"] != result["mastery"]
        assert result["level"] in {"URGENT", "HIGH", "MEDIUM", "LOW", "MAINTAIN", "DEFERRED"}
        saved = PriorityDecision.query.filter_by(user_id=user.id, topic_id=topic.id).order_by(PriorityDecision.id.desc()).first()
        assert saved is not None
        assert saved.engine_version == "v13.0"
        assert saved.evidence["exam_days_remaining"] == 3


def test_learner_state_and_debt_are_persistent(app, db):
    from app.services.v13_engine import update_learner_state, rebuild_academic_debt
    from app.models import ScheduleEntry
    with app.app_context():
        user = User(name="Learner", email="learner-v13@example.com", password_hash="x", email_verified=True)
        db.session.add(user); db.session.flush()
        semester = Semester(user_id=user.id, semester_name="V13", start_date=local_today(), end_date=local_today()+timedelta(days=90))
        db.session.add(semester); db.session.flush()
        unit = Unit(semester_id=semester.id, unit_name="Systems", exam_date=local_today()+timedelta(days=20), difficulty_level="Medium")
        db.session.add(unit); db.session.flush()
        topic = Topic(unit_id=unit.id, topic_name="Evidence", mastery_score=55)
        db.session.add(topic); db.session.flush()
        entry = ScheduleEntry(user_id=user.id, topic_id=topic.id, scheduled_date=local_today(), duration_minutes=45, status="Missed")
        db.session.add(entry); db.session.commit()
        state = update_learner_state(user.id, topic.id)
        debt = rebuild_academic_debt(user.id)[0]
        assert state is not None and state.model_version == "core-v2.0"
        assert state.mastery_estimate == 55 and state.mastery_detail["n"] == 0   # no quiz evidence: legacy value is the fallback
        assert debt.missed_activities == 1 and debt.debt_score > 0


def test_readiness_and_mock_exam_are_evidence_bounded(app, db):
    from app.services.v13_engine import compute_readiness, create_mock_exam
    with app.app_context():
        user = User(name="Exam", email="exam-v13@example.com", password_hash="x", email_verified=True)
        db.session.add(user); db.session.flush()
        semester = Semester(user_id=user.id, semester_name="V13", start_date=local_today(), end_date=local_today()+timedelta(days=90))
        db.session.add(semester); db.session.flush()
        unit = Unit(semester_id=semester.id, unit_name="Exam Systems", exam_date=local_today()+timedelta(days=7), difficulty_level="High")
        db.session.add(unit); db.session.flush()
        topic = Topic(unit_id=unit.id, topic_name="Blueprints", mastery_score=65)
        db.session.add(topic); db.session.commit()
        readiness = compute_readiness(user.id, unit.id)
        assert 0 <= readiness.readiness_score <= 100
        assert readiness.confidence <= 1
        from app.services.mock_exam_service import MockExamError
        with pytest.raises(MockExamError):          # an exam cannot be built from no questions
            create_mock_exam(user.id, unit.id, mode="personalized", count=20)
        from app.models import Question
        for i in range(3):
            db.session.add(Question(topic_id=topic.id, question_text=f"Q{i}?", question_type="definition",
                                    correct_answer="a", difficulty_level="Medium"))
        db.session.commit()
        exam = create_mock_exam(user.id, unit.id, mode="personalized", count=20)
        assert exam.user_id == user.id and len(exam.question_ids) == 3
        assert exam.mode == "personalized"

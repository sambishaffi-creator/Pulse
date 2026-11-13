"""Risk v2 data layer: gather per-UNIT signals, then hand them to MSRI (learning_core).

`compute_unit_risk` is the full version used on the student's own pages.
`compute_unit_risk_light` uses only data already loaded with the unit (no extra
queries) and is used by the institution dashboard, which must stay O(1) queries
no matter how many students exist.
"""
from sqlalchemy import func

from app.extensions import db
from app.feature_models import LearnerState
from app.models import QuizSession, ScheduleEntry, Topic
from app.services import learning_core as lc
from app.services.decision_engine import compute_topic_priority
from app.utils.time_utils import local_today, utcnow


def _days_to_exam(unit):
    return max(0, (unit.exam_date - local_today()).days) if unit.exam_date else None


def _result(out, unit):
    return {"score": out["score"], "level": out["level"], "reasons": out["reasons"],
            "mastery": round(out.get("mean_mastery", 0.0), 1), "factors": out["factors"],
            "weights": out["weights"], "algorithm": out["algorithm"], "unit_id": unit.id}


def compute_unit_risk(user, unit):
    topics = list(unit.topics or [])
    topic_ids = [t.id for t in topics]
    mean_mastery = sum(float(t.mastery_score or 0) for t in topics) / max(1, len(topics))
    days = _days_to_exam(unit)
    now = utcnow()

    missed = completed = 0
    pending_minutes = 0.0
    last_activity = None
    if topic_ids:
        for status, n, minutes in (db.session.query(ScheduleEntry.status, func.count(ScheduleEntry.id), func.coalesce(func.sum(ScheduleEntry.duration_minutes), 0))
                                   .filter(ScheduleEntry.user_id == user.id, ScheduleEntry.topic_id.in_(topic_ids))
                                   .group_by(ScheduleEntry.status).all()):
            if status == "Missed":
                missed = n
            elif status == "Completed":
                completed = n
            elif status in ("Pending", "InProgress"):
                pending_minutes += float(minutes or 0)
        last_quiz = (db.session.query(func.max(QuizSession.session_date))
                     .filter(QuizSession.user_id == user.id, QuizSession.topic_id.in_(topic_ids)).scalar())
        last_done = (db.session.query(func.max(ScheduleEntry.ended_at))
                     .filter(ScheduleEntry.user_id == user.id, ScheduleEntry.topic_id.in_(topic_ids), ScheduleEntry.status == "Completed").scalar())
        last_activity = max([d for d in (last_quiz, last_done) if d], default=None)
        assessed = (db.session.query(func.count(func.distinct(QuizSession.topic_id)))
                    .filter(QuizSession.user_id == user.id, QuizSession.topic_id.in_(topic_ids), QuizSession.score.isnot(None)).scalar()) or 0
        priorities = [float(compute_topic_priority(user, t, persist=False)["score"]) for t in topics]   # fresh, not stored
        states = LearnerState.query.filter(LearnerState.user_id == user.id, LearnerState.topic_id.in_(topic_ids)).all()
    else:
        assessed, priorities, states = 0, [], []

    speeds = [s.recent_speed for s in states if s.recent_speed is not None]
    accs = [s.recent_accuracy for s in states if s.recent_accuracy is not None]
    biases = [s.confidence_bias for s in states if s.attempt_count]
    signals = {
        "mean_mastery": mean_mastery, "topic_priorities": priorities, "days_to_exam": days,
        "pending_minutes": pending_minutes,
        "daily_capacity_minutes": float(user.study_hours_per_day or 2.0) * 60.0,
        "missed": missed, "completed": completed,
        "days_since_activity": ((now - last_activity).total_seconds() / 86400) if last_activity else None,
        "topics_total": len(topics), "topics_assessed": int(assessed),
        "avg_seconds_per_question": (sum(speeds) / len(speeds)) if speeds else None,
        "recent_accuracy": (sum(accs) / len(accs)) if accs else None,
        "confidence_bias": (sum(biases) / len(biases)) if biases else 0.0,
    }
    out = lc.compute_risk_index(signals)
    out["mean_mastery"] = mean_mastery
    return _result(out, unit)


def compute_unit_risk_light(unit, pending, missed, completed=0):
    """No extra queries: uses the unit's loaded topics plus the student's schedule counts."""
    topics = list(unit.topics or [])
    mean_mastery = sum(float(t.mastery_score or 0) for t in topics) / max(1, len(topics))
    assessed = sum(1 for t in topics if t.last_studied)
    signals = {
        "mean_mastery": mean_mastery, "days_to_exam": _days_to_exam(unit),
        "pending_minutes": pending * 45.0, "daily_capacity_minutes": 120.0,
        "missed": missed, "completed": completed,
        "days_since_activity": None if not assessed else 0.0,
        "topics_total": len(topics), "topics_assessed": assessed,
    }
    out = lc.compute_risk_index(signals)
    out["mean_mastery"] = mean_mastery
    return _result(out, unit)

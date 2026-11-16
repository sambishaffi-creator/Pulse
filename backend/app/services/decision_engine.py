"""StudyPulse V13 academic decision engine.

This is the canonical prioritisation layer.  Mastery is treated as one signal,
not as priority itself.  Every recommendation is persisted with its evidence,
reasoning, confidence and engine version so the UI and scheduler can explain
why an activity was selected.
"""
from datetime import date, datetime, timedelta
from statistics import mean

from sqlalchemy import func

from app.extensions import db
from app.feature_models import EvidenceEvent, Misconception, PriorityDecision, ReviewItem, LearnerState, AcademicDebt
from app.models import Question, QuizSession, Response, ScheduleEntry, Topic, Unit
from app.utils.time_utils import utcnow, local_today, local_now

ENGINE_VERSION = "v13.0"
LEVELS = ("URGENT", "HIGH", "MEDIUM", "LOW", "MAINTAIN", "DEFERRED")


def _clamp(value, lo=0.0, hi=100.0):
    return max(lo, min(hi, float(value)))


def _level(score):
    if score >= 80:
        return "URGENT"
    if score >= 65:
        return "HIGH"
    if score >= 45:
        return "MEDIUM"
    if score >= 25:
        return "LOW"
    if score >= 10:
        return "MAINTAIN"
    return "DEFERRED"


def _days_to_exam(unit):
    return max(0, (unit.exam_date - local_today()).days) if unit.exam_date else 999


def _exam_urgency(days):
    if days <= 3:
        return 100.0
    if days <= 7:
        return 90.0
    if days <= 14:
        return 75.0
    if days <= 30:
        return 55.0
    if days <= 60:
        return 30.0
    return 10.0


def _recent_quiz_data(user_id, topic_id, limit=8):
    sessions = (QuizSession.query.filter_by(user_id=user_id, topic_id=topic_id)
                .filter(QuizSession.score.isnot(None))
                .order_by(QuizSession.session_date.desc()).limit(limit).all())
    scores = [float(s.score) for s in sessions if s.score is not None]
    if not scores:
        return None, None, 50.0  # no history: neutral trend
    recent = scores[0]
    trend = 50.0 if len(scores) < 2 else _clamp((recent - mean(scores[1:])) + 50, 0, 100)
    avg = mean(scores)
    return recent, avg, trend


def _confidence_calibration(user_id, topic_id):
    sessions = (QuizSession.query.filter_by(user_id=user_id, topic_id=topic_id)
                .filter(QuizSession.score.isnot(None), QuizSession.confidence_rating.isnot(None))
                .order_by(QuizSession.session_date.desc()).limit(8).all())
    if not sessions:
        return None
    gaps = [abs((float(s.confidence_rating) - 1) * 25 - float(s.score)) for s in sessions]
    return _clamp(100 - mean(gaps))


def _missed_score(user_id, topic_id):
    count = (ScheduleEntry.query.filter_by(user_id=user_id, topic_id=topic_id, status="Missed").count())
    return _clamp(count * 25)


def _decay_score(topic):
    if not topic.last_studied:
        return 75.0
    days = max(0, (utcnow() - topic.last_studied).total_seconds() / 86400)
    return _clamp(days * 6)


def compute_topic_priority(user, topic, persist=True):
    unit = topic.unit
    learner_state = LearnerState.query.filter_by(user_id=user.id, topic_id=topic.id).first()
    mastery = _clamp(float(learner_state.mastery_estimate if learner_state else topic.mastery_score or 0))
    mastery_gap = 100 - mastery
    days = _days_to_exam(unit)
    recent, average, trend = _recent_quiz_data(user.id, topic.id)
    calibration = _confidence_calibration(user.id, topic.id)
    misconceptions = Misconception.query.filter_by(user_id=user.id, topic_id=topic.id, resolved_at=None).all()
    misconception_score = _clamp(sum(float(m.severity or 0.5) for m in misconceptions) * 25)
    missed_score = _missed_score(user.id, topic.id)
    decay_score = _decay_score(topic)
    retention = float(learner_state.retention_estimate) if learner_state else None
    if retention is not None:
        decay_score = max(decay_score, 100 - retention)
    debt = AcademicDebt.query.filter_by(user_id=user.id, topic_id=topic.id, status="open").first()
    debt_score = _clamp(float(debt.recovery_priority)) if debt else 0.0
    review = ReviewItem.query.filter_by(user_id=user.id, topic_id=topic.id).first()
    review_due = bool(review and review.due_at and review.due_at <= utcnow())
    review_score = 75.0 if review_due else 0.0

    # Weights are explicit and inspectable. They sum to 102.5, not 100: the last term (evidence freshness) was added on
    # top of nine weights that already total 100. The final score is clamped to 100, and the freshness term is small
    # (0.5 or 1.75 points), so the effect is minor; the weights are left unchanged to keep scores comparable over time.
    components = {
        "mastery_gap": mastery_gap * 0.25,
        "exam_urgency": _exam_urgency(days) * 0.20,
        "performance_trend": (100 - trend) * 0.15,
        "missed_sessions": missed_score * 0.10,
        "misconceptions": misconception_score * 0.10,
        "knowledge_decay": decay_score * 0.05,
        "review_due": review_score * 0.05,
        "confidence_miscalibration": ((100 - calibration) if calibration is not None else 0) * 0.05,
        "academic_debt": debt_score * 0.05,
        "evidence_freshness": 20.0 * 0.025 if recent is None else 70.0 * 0.025,
    }
    score = _clamp(sum(components.values()))
    level = _level(score)

    reasons = []
    if mastery < 70:
        reasons.append(f"Mastery is {mastery:.0f}%, below the 70% target.")
    if days <= 14:
        reasons.append(f"Exam is {days} day(s) away.")
    if recent is None:
        reasons.append("There is not yet enough recent assessment evidence.")
    elif recent < 70:
        reasons.append(f"Recent quiz performance is {recent:.0f}%.")
    if misconceptions:
        reasons.append(f"{len(misconceptions)} unresolved misconception pattern(s) are attached to this topic.")
    if missed_score:
        reasons.append("The topic has missed scheduled study activity.")
    if review_due:
        reasons.append("The topic is due for spaced review.")
    if debt_score > 0:
        reasons.append(f"Academic debt is {debt_score:.0f}, based on missed scheduled work.")
    if decay_score >= 40:
        reasons.append("Recent study evidence suggests knowledge-decay risk.")

    if level == "URGENT":
        action = "diagnose_then_practice"
    elif level == "HIGH":
        action = "targeted_practice"
    elif review_due:
        action = "spaced_review"
    elif mastery < 70:
        action = "learn_then_practice"
    else:
        action = "mixed_retrieval"

    evidence = {
        "mastery": round(mastery, 2),
        "recent_quiz_score": round(recent, 2) if recent is not None else None,
        "average_quiz_score": round(average, 2) if average is not None else None,
        "performance_trend_signal": round(trend, 2),
        "exam_days_remaining": days,
        "unresolved_misconceptions": len(misconceptions),
        "missed_sessions": int(missed_score / 25),
        "knowledge_decay_signal": round(decay_score, 2),
        "review_due": review_due,
        "confidence_calibration": round(calibration, 2) if calibration is not None else None,
        "retention_estimate": round(retention, 2) if retention is not None else None,
        "academic_debt": round(debt_score, 2),
        "components": {k: round(v, 2) for k, v in components.items()},
    }
    confidence = _clamp(45 + (20 if recent is not None else 0) + (15 if calibration is not None else 0)
                        + (10 if misconceptions or review else 0) + (10 if topic.last_studied else 0)) / 100

    decision = None
    if persist:
        # Reads (dashboard, queue, schedule) call this repeatedly; only store a new
        # decision when it differs from the latest one or the latest is stale.
        previous = (PriorityDecision.query.filter_by(user_id=user.id, topic_id=topic.id)
                    .order_by(PriorityDecision.calculated_at.desc()).first())
        if (previous is not None and previous.level == level and abs(float(previous.score) - round(score, 2)) < 0.01
                and previous.calculated_at and utcnow() - previous.calculated_at < timedelta(hours=6)):
            decision = previous
    if persist and decision is None:
        decision = PriorityDecision(
            user_id=user.id, topic_id=topic.id, unit_id=unit.id, score=round(score, 2),
            level=level, evidence=evidence, reasons=reasons, recommended_action=action,
            expected_benefit="Reduce the highest current academic risk using the strongest available learner evidence.",
            estimated_minutes=int(user.max_study_session_minutes or 45), confidence=round(confidence, 3),
            engine_version=ENGINE_VERSION, calculated_at=utcnow(),
        )
        db.session.add(decision)
    return {
        "topic_id": topic.id, "topic_name": topic.topic_name, "unit_id": unit.id,
        "unit_name": unit.unit_name, "score": round(score, 2), "level": level,
        "mastery": round(mastery, 2), "evidence": evidence, "reasons": reasons,
        "recommended_action": action, "expected_benefit": "Reduce the highest current academic risk using the strongest available learner evidence.",
        "estimated_minutes": int(user.max_study_session_minutes or 45), "confidence": round(confidence, 3),
        "engine_version": ENGINE_VERSION,
    }


def recompute_priorities(user, persist=True):
    topics = (Topic.query.join(Unit).filter(Unit.semester.has(user_id=user.id)).all())
    results = [compute_topic_priority(user, topic, persist=persist) for topic in topics]
    results.sort(key=lambda item: (-item["score"], item["topic_id"]))
    if persist:
        db.session.commit()
    return results


def latest_priorities(user_id, topic_ids=None):
    query = PriorityDecision.query.filter_by(user_id=user_id)
    if topic_ids:
        query = query.filter(PriorityDecision.topic_id.in_(topic_ids))
    rows = query.order_by(PriorityDecision.topic_id.asc(), PriorityDecision.calculated_at.desc()).all()
    latest = {}
    for row in rows:
        latest.setdefault(row.topic_id, row)
    return latest

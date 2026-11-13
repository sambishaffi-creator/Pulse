from flask import Blueprint, jsonify, g
from app.models import Unit, Semester, QuizSession, ScheduleEntry
from app.utils.auth_utils import login_required

analytics_bp = Blueprint("analytics", __name__, url_prefix="/api/dashboard")


@analytics_bp.get("")
@login_required
def dashboard():
    user = g.current_user
    units = Unit.query.join(Semester).filter(Semester.user_id == user.id).all()

    unit_data = []
    for u in units:
        unit_data.append({
            "unit_id": u.id,
            "unit_name": u.unit_name,
            "progress": u.progress(),
            "difficulty_level": u.difficulty_level,
            "exam_date": u.exam_date.isoformat(),
            "topics": [t.as_dict() for t in u.topics],
        })

    # Build a simple performance trend: quiz sessions ordered by date with
    # their unit name, for the frontend to plot per-unit trend lines.
    trend = []
    for u in units:
        topic_ids = [t.id for t in u.topics]
        if not topic_ids:
            continue
        sessions = QuizSession.query.filter(QuizSession.topic_id.in_(topic_ids), QuizSession.score.isnot(None)).order_by(QuizSession.session_date.asc()).all()
        for s in sessions:
            trend.append({
                "unit_name": u.unit_name,
                "date": s.session_date.isoformat(),
                "score": float(s.score or 0),
            })

    total_sessions = ScheduleEntry.query.filter_by(user_id=user.id).count()
    completed_sessions = ScheduleEntry.query.filter_by(user_id=user.id, status="Completed").count()
    completion_rate = round((completed_sessions / total_sessions) * 100, 1) if total_sessions else 0.0
    actual_seconds = sum(int(e.actual_duration_seconds or 0) for e in ScheduleEntry.query.filter_by(user_id=user.id, status="Completed").all())
    planned_seconds = sum(int(e.duration_minutes or 0) * 60 for e in ScheduleEntry.query.filter_by(user_id=user.id).all())

    return jsonify({
        "units": unit_data,
        "trend": trend,
        "session_completion_rate": completion_rate,
        "actual_study_seconds": actual_seconds,
        "planned_study_seconds": planned_seconds,
    }), 200

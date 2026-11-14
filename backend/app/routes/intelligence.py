"""StudyPulse Intelligence API: goals, risk, spaced repetition, knowledge graph,
focus analytics, smart recovery, exam simulation, collaboration, portfolio,
institution analytics, security centre and data portability."""
import json
import re
import secrets
from datetime import date, datetime, timedelta

from flask import Blueprint, Response, g, jsonify, request
from sqlalchemy import func
from sqlalchemy.orm import joinedload

from app.utils.validators import coerce_id
from app.extensions import db, limiter
from app.utils.validators import text_field
from app.feature_models import (
    AcademicGoal,
    AIReviewItem,
    AssignmentAnalysis,
    ExamSimulation,
    FocusSession,
    KnowledgeEdge,
    KnowledgeNode,
    PortfolioItem,
    ReviewItem,
    RiskSnapshot,
    SecurityEvent,
    SourceFragment,
    StudyGroup,
    StudyGroupMember,
)
from app.models import PDFUpload, Question, QuizSession, Role, ScheduleEntry, Semester, Topic, Unit, User
from app.services.ai_service import assignment_analysis as ai_assignment_analysis
from app.services.ai_service import tutor as ai_tutor
from app.utils.auth_utils import login_required, roles_required
from app.utils.time_utils import utcnow, local_today, local_now

intelligence_bp = Blueprint("intelligence", __name__, url_prefix="/api/intelligence")


class InputError(ValueError):
    """Raised by the _as_* helpers below; turned into a 400 by the handler."""


@intelligence_bp.errorhandler(InputError)
def _handle_input_error(exc):
    return jsonify({"error": str(exc)}), 400


def _as_int(value, name, default=None, lo=None, hi=None):
    """Parse an int from JSON input, raising InputError (-> HTTP 400) instead
    of letting int() raise a ValueError that would surface as a 500."""
    if value is None or value == "":
        if default is None:
            raise InputError(f"{name} is required")
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise InputError(f"{name} must be an integer")
    if lo is not None:
        number = max(lo, number)
    if hi is not None:
        number = min(hi, number)
    return number


def _as_float(value, name, default=None):
    if value is None or value == "":
        if default is None:
            raise InputError(f"{name} is required")
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise InputError(f"{name} must be a number")
    if number != number or number in (float("inf"), float("-inf")):
        raise InputError(f"{name} must be a finite number")
    return number


def _owned(model, ident):
    return model.query.filter_by(id=ident, user_id=g.current_user.id).first()


def _owned_units_query(user_id):
    return Unit.query.join(Unit.semester).filter(Semester.user_id == user_id)


def _owned_topics_query(user_id):
    return Topic.query.join(Unit).join(Unit.semester).filter(Semester.user_id == user_id)


def _schedule_counts(user_id):
    """(pending, missed) schedule-entry counts for one user, in one query."""
    rows = (
        db.session.query(ScheduleEntry.status, func.count(ScheduleEntry.id))
        .filter(ScheduleEntry.user_id == user_id, ScheduleEntry.status.in_(("Pending", "Missed")))
        .group_by(ScheduleEntry.status)
        .all()
    )
    counts = dict(rows)
    return counts.get("Pending", 0), counts.get("Missed", 0)


def _risk(unit, pending, missed, user=None):
    """Exam-readiness risk for one unit using MSRI (Multi-Signal Risk Index, see learning_core).

    With `user` it uses every signal (per-unit missed sessions, priority pressure, forgetting,
    quiz speed, calibration, engagement, workload).  Without it (institution dashboard) it uses a
    query-free approximation.  Returns (score, level, reasons, mastery) like the old rule.
    """
    from app.services.risk_service import compute_unit_risk, compute_unit_risk_light
    r = compute_unit_risk(user, unit) if user is not None else compute_unit_risk_light(unit, pending, missed)
    return r["score"], r["level"], r["reasons"], r["mastery"]


def _risk_full(user, unit):
    from app.services.risk_service import compute_unit_risk
    return compute_unit_risk(user, unit)


def _ensure_review(user, topic):
    item = ReviewItem.query.filter_by(user_id=user.id, topic_id=topic.id).first()
    if not item:
        item = ReviewItem(user_id=user.id, topic_id=topic.id, due_at=utcnow())
        db.session.add(item)
    return item


def _streak(user):
    dates = {
        e.scheduled_date
        for e in ScheduleEntry.query.filter_by(user_id=user.id, status="Completed").all()
    }
    day = local_today()
    streak = 0
    while day in dates:
        streak += 1
        day -= timedelta(days=1)
    return streak


@intelligence_bp.get("/overview")
@login_required
def overview():
    user = g.current_user
    units = _owned_units_query(user.id).options(joinedload(Unit.topics)).all()
    pending, missed = _schedule_counts(user.id)

    # Latest snapshot per unit in one query instead of one query per unit.
    latest = {}
    if units:
        for snap in (
            RiskSnapshot.query.filter(RiskSnapshot.user_id == user.id, RiskSnapshot.unit_id.in_([u.id for u in units]))
            .order_by(RiskSnapshot.calculated_at.asc())
            .all()
        ):
            latest[snap.unit_id] = snap  # ascending order => last write wins => newest

    risks = []
    for unit in units:
        full = _risk_full(user, unit)
        score, level, reasons, mastery = full["score"], full["level"], full["reasons"], full["mastery"]
        risks.append({
            "unit_id": unit.id,
            "unit_name": unit.unit_name,
            "score": score,
            "level": level,
            "mastery": mastery,
            "reasons": reasons,
            "factors": full["factors"],
            "algorithm": full["algorithm"],
            "exam_date": unit.exam_date.isoformat(),
        })
        snap = latest.get(unit.id)
        if not snap or (utcnow() - snap.calculated_at).total_seconds() > 3600:
            db.session.add(RiskSnapshot(user_id=user.id, unit_id=unit.id, score=score, level=level, reasons=reasons))
    db.session.commit()

    due = ReviewItem.query.filter(ReviewItem.user_id == user.id, ReviewItem.due_at <= utcnow()).count()
    completed = ScheduleEntry.query.filter_by(user_id=user.id, status="Completed").count()
    focus_seconds = (
        db.session.query(func.coalesce(func.sum(FocusSession.focused_seconds), 0))
        .filter(FocusSession.user_id == user.id)
        .scalar()
    )
    goals = AcademicGoal.query.filter_by(user_id=user.id, status="active").all()
    from app.services import pilot_service as ps
    return jsonify({
        "risk": risks,
        "risk_interpretation": ps.RISK_NOTE, "risk_calibration": ps.calibration_status(),
        "reviews_due": due,
        "goals": [
            {
                "id": x.id,
                "title": x.title,
                "target_value": x.target_value,
                "target_type": x.target_type,
                "due_date": x.due_date.isoformat() if x.due_date else None,
            }
            for x in goals
        ],
        "productivity": {
            "completed_sessions": completed,
            "missed_sessions": missed,
            "focus_minutes": round(int(focus_seconds or 0) / 60, 1),
        },
        "gamification": {"streak_days": _streak(user), "points": completed * 10 + due * 2},
    })


def _goal_dict(x):
    return {
        "id": x.id,
        "title": x.title,
        "target_type": x.target_type,
        "target_value": x.target_value,
        "unit_id": x.unit_id,
        "due_date": x.due_date.isoformat() if x.due_date else None,
        "status": x.status,
    }


@intelligence_bp.route("/goals", methods=["GET", "POST"])
@login_required
def goals():
    user = g.current_user
    if request.method == "GET":
        return jsonify({"goals": [_goal_dict(x) for x in AcademicGoal.query.filter_by(user_id=user.id).all()]})

    data = request.get_json(silent=True) or {}
    unit_id = data.get("unit_id")      # validated by _as_int below (400 on bad input)
    if unit_id not in (None, ""):
        unit_id = _as_int(unit_id, "unit_id")
        # A goal may only reference one of the student's own units.
        if not _owned_units_query(user.id).filter(Unit.id == unit_id).first():
            return jsonify({"error": "Unit not found"}), 404
    else:
        unit_id = None
    due_date = None
    if data.get("due_date"):
        try:
            due_date = date.fromisoformat(str(data["due_date"]))
        except ValueError:
            raise InputError("due_date must be an ISO date (YYYY-MM-DD)")
    if AcademicGoal.query.filter_by(user_id=user.id).count() >= 100:
        return jsonify({"error": "You can have at most 100 goals."}), 400
    goal = AcademicGoal(
        user_id=user.id,
        title=str(data.get("title", "Academic goal"))[:160],
        target_type=str(data.get("target_type", "mastery"))[:40],
        target_value=_as_float(data.get("target_value"), "target_value", default=70.0),
        unit_id=unit_id,
        due_date=due_date,
    )
    db.session.add(goal)
    db.session.commit()
    return jsonify({"goal": {"id": goal.id, "title": goal.title}}), 201


@intelligence_bp.patch("/goals/<int:goal_id>")
@login_required
def update_goal(goal_id):
    goal = _owned(AcademicGoal, goal_id)
    if not goal:
        return jsonify({"error": "Goal not found"}), 404
    data = request.get_json(silent=True) or {}
    status = str(data.get("status", goal.status))
    if status not in {"active", "completed", "abandoned"}:
        raise InputError("status must be one of: active, completed, abandoned")
    goal.status = status
    goal.target_value = _as_float(data.get("target_value"), "target_value", default=goal.target_value)
    db.session.commit()
    return jsonify({"ok": True})


@intelligence_bp.get("/risk")
@login_required
def risk():
    user = g.current_user
    pending, missed = _schedule_counts(user.id)
    out = []
    for unit in _owned_units_query(user.id).options(joinedload(Unit.topics)).all():
        full = _risk_full(user, unit)
        out.append({
            "unit_id": unit.id,
            "unit_name": unit.unit_name,
            "score": full["score"],
            "level": full["level"],
            "mastery": full["mastery"],
            "reasons": full["reasons"],
            "factors": full["factors"],
            "weights": full["weights"],
            "algorithm": full["algorithm"],
        })
    from app.services import pilot_service as ps
    return jsonify({"risk": out, "interpretation": ps.RISK_NOTE, "calibration": ps.calibration_status()})


@intelligence_bp.route("/reviews", methods=["GET", "POST"])
@login_required
def reviews():
    user = g.current_user
    if request.method == "GET":
        items = (
            ReviewItem.query.options(joinedload(ReviewItem.topic))
            .filter_by(user_id=user.id)
            .order_by(ReviewItem.due_at.asc())
            .limit(100)
            .all()
        )
        return jsonify({
            "reviews": [
                {
                    "id": x.id,
                    "topic_id": x.topic_id,
                    "topic_name": x.topic.topic_name if x.topic else None,
                    "due_at": x.due_at.isoformat(),
                    "interval_days": x.interval_days,
                    "repetitions": x.repetitions,
                    "ease": x.ease,
                    "last_score": x.last_score,
                }
                for x in items
            ]
        })

    data = request.get_json(silent=True) or {}
    topic = db.session.get(Topic, _as_int(data.get("topic_id"), "topic_id"))
    if not topic or topic.unit.semester.user_id != user.id:
        return jsonify({"error": "Topic not found"}), 404
    item = _ensure_review(user, topic)
    score = max(0.0, min(100.0, _as_float(data.get("score"), "score", default=0.0)))
    if score >= 85:
        item.interval_days = max(2, round(item.interval_days * item.ease * 1.3))
        item.ease = min(3.0, item.ease + 0.1)
    elif score >= 70:
        item.interval_days = max(1, round(item.interval_days * 1.4))
    else:
        item.interval_days = 1
        item.ease = max(1.3, item.ease - 0.2)
    item.repetitions += 1
    item.last_score = score
    item.due_at = utcnow() + timedelta(days=item.interval_days)
    db.session.commit()
    return jsonify({"review": {"id": item.id, "next_due": item.due_at.isoformat(), "interval_days": item.interval_days}})


@intelligence_bp.post("/recovery")
@login_required
def recovery():
    """Reflow missed/future work into available days without stacking an
    unrealistic amount of work onto one day. The algorithm preserves topic
    identity and prioritises overdue work, then exam proximity and mastery."""
    user = g.current_user
    today = local_today()
    base = ScheduleEntry.query.options(joinedload(ScheduleEntry.topic).joinedload(Topic.unit)).filter_by(
        user_id=user.id, status="Pending"
    )
    overdue = base.filter(ScheduleEntry.scheduled_date < today).order_by(ScheduleEntry.scheduled_date.asc()).limit(100).all()
    future = base.filter(ScheduleEntry.scheduled_date >= today).all()
    all_work = overdue + future
    if not all_work:
        return jsonify({"message": "No pending work needs recovery.", "moved": 0, "plan": []})

    def priority(entry):
        topic = entry.topic
        mastery = float(topic.mastery_score or 0) if topic else 0
        exam = (topic.unit.exam_date - today).days if topic and topic.unit and topic.unit.exam_date else 999
        is_overdue = 1 if entry.scheduled_date < today else 0
        return (is_overdue, max(0, 30 - exam), max(0, 70 - mastery), -entry.id)

    all_work.sort(key=priority, reverse=True)
    daily_minutes = {}
    # Respect the user's configured daily study limit where available.
    daily_cap = max(60, int((user.study_hours_per_day or 2.0) * 60))
    moved = 0
    plan = []
    cursor = today
    for entry in all_work[:100]:
        duration = int(entry.duration_minutes or 45)
        while daily_minutes.get(cursor, 0) + duration > daily_cap:
            cursor += timedelta(days=1)
        old = entry.scheduled_date
        entry.scheduled_date = cursor
        daily_minutes[cursor] = daily_minutes.get(cursor, 0) + duration
        if old != cursor:
            moved += 1
        plan.append({
            "entry_id": entry.id,
            "topic_id": entry.topic_id,
            "topic_name": entry.topic.topic_name if entry.topic else None,
            "date": cursor.isoformat(),
            "duration_minutes": entry.duration_minutes,
        })
        if daily_minutes[cursor] >= daily_cap:
            cursor += timedelta(days=1)
    db.session.commit()
    return jsonify({
        "message": f"Recovery plan created for {moved} session(s).",
        "moved": moved,
        "daily_cap_minutes": daily_cap,
        "plan": plan,
    })


@intelligence_bp.get("/knowledge-graph")
@login_required
def knowledge_graph():
    user = g.current_user
    topics = _owned_topics_query(user.id).all()
    # One query for all existing nodes, instead of one lookup per topic.
    node_for = {n.topic_id: n for n in KnowledgeNode.query.filter_by(user_id=user.id).all()}
    for topic in topics:
        node = node_for.get(topic.id)
        if not node:
            node = KnowledgeNode(user_id=user.id, topic_id=topic.id, name=topic.topic_name, mastery=0.0)
            db.session.add(node)
            node_for[topic.id] = node
        node.name = topic.topic_name
        node.mastery = float(topic.mastery_score or 0)
    db.session.flush()  # assigns ids to newly created nodes in one round trip
    nodes = [
        {
            "id": node_for[t.id].id,
            "name": node_for[t.id].name,
            "mastery": node_for[t.id].mastery,
            "topic_id": t.id,
            "learning_objective": node_for[t.id].learning_objective,
            "prerequisite_ids": node_for[t.id].prerequisite_ids or [],
        }
        for t in topics
    ]
    db.session.commit()
    edges = KnowledgeEdge.query.filter_by(user_id=user.id).all()
    return jsonify({
        "nodes": nodes,
        "edges": [{"id": e.id, "source": e.source_id, "target": e.target_id, "relation": e.relation} for e in edges],
    })


@intelligence_bp.post("/knowledge-graph/edges")
@login_required
def add_knowledge_edge():
    user = g.current_user
    data = request.get_json(silent=True) or {}
    source = KnowledgeNode.query.filter_by(id=data.get("source_id"), user_id=user.id).first()
    target = KnowledgeNode.query.filter_by(id=data.get("target_id"), user_id=user.id).first()
    if not source or not target or source.id == target.id:
        return jsonify({"error": "Invalid knowledge-graph nodes"}), 400
    relation = str(data.get("relation", "prerequisite"))[:40]
    if data.get("learning_objective"):
        source.learning_objective = str(data["learning_objective"])[:1000]
    if relation == "prerequisite":
        ids = list(target.prerequisite_ids or [])
        if source.id not in ids:
            ids.append(source.id)
        target.prerequisite_ids = ids[:100]
    edge = KnowledgeEdge.query.filter_by(user_id=user.id, source_id=source.id, target_id=target.id).first()
    if not edge:
        edge = KnowledgeEdge(user_id=user.id, source_id=source.id, target_id=target.id, relation=relation)
        db.session.add(edge)
    else:
        edge.relation = relation
    db.session.commit()
    return jsonify({"id": edge.id, "source": edge.source_id, "target": edge.target_id, "relation": edge.relation}), 201


@intelligence_bp.route("/focus", methods=["GET", "POST"])
@login_required
def focus():
    user = g.current_user
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        session = FocusSession(
            user_id=user.id,
            planned_minutes=_as_int(data.get("planned_minutes"), "planned_minutes", default=25, lo=1, hi=600),
            focused_seconds=_as_int(data.get("focused_seconds"), "focused_seconds", default=0, lo=0, hi=86400),
            interruptions=_as_int(data.get("interruptions"), "interruptions", default=0, lo=0, hi=1000),
            ended_at=utcnow(),
        )
        db.session.add(session)
        db.session.commit()
        return jsonify({"id": session.id}), 201
    sessions = (
        FocusSession.query.filter_by(user_id=user.id).order_by(FocusSession.started_at.desc()).limit(90).all()
    )
    return jsonify({
        "sessions": [
            {
                "id": x.id,
                "started_at": x.started_at.isoformat(),
                "focused_minutes": round((x.focused_seconds or 0) / 60, 1),
                "interruptions": x.interruptions,
                "planned_minutes": x.planned_minutes,
            }
            for x in sessions
        ]
    })


_WORD_RE = re.compile(r"[a-zA-Z0-9]{3,}")


@intelligence_bp.post("/tutor")
@login_required
@limiter.limit("60 per hour")
def tutor():
    user = g.current_user
    data = request.get_json(silent=True) or {}
    mode = str(data.get("mode", "explain")).lower()
    question = str(data.get("question", "")).strip()[:2000]
    topic_id = coerce_id(data.get("topic_id"))
    if not question:
        return jsonify({"error": "Question is required"}), 400

    owned_topics = _owned_topics_query(user.id).all()
    owned_topic_ids = [t.id for t in owned_topics]
    context = []
    if topic_id not in (None, ""):
        topic = next((t for t in owned_topics if str(t.id) == str(topic_id)), None)
        if topic:
            context.append(f"Topic: {topic.topic_name}")
            context.append(f"Current mastery: {float(topic.mastery_score or 0):.0f}%")
            if topic.questions:
                context.append(f"Question-bank items available: {len(topic.questions)}")
            recent = (
                QuizSession.query.filter_by(user_id=user.id, topic_id=topic.id)
                .filter(QuizSession.score.isnot(None))
                .order_by(QuizSession.session_date.desc())
                .first()
            )
            if recent:
                context.append(f"Latest quiz score: {float(recent.score):.0f}%")

    # Retrieval over the student's own authorized source corpus: a small
    # deterministic keyword scorer first, then only the top fragments go to
    # the LLM.
    q_terms = set(_WORD_RE.findall(question.lower()))
    retrieved = []
    if owned_topic_ids:
        fragments = (
            SourceFragment.query.join(PDFUpload, SourceFragment.document_id == PDFUpload.id)
            .filter(PDFUpload.topic_id.in_(owned_topic_ids))
            .limit(500)
            .all()
        )
        scored = []
        for frag in fragments:
            words = set(_WORD_RE.findall((frag.text or "").lower()))
            overlap = len(q_terms & words)
            if overlap:
                scored.append((overlap, frag))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        for overlap, frag in scored[:5]:
            retrieved.append({
                "score": overlap,
                "document_id": frag.document_id,
                "section_id": frag.section_id,
                "page_number": frag.page_number,
                "text": frag.text[:3500],
            })
    if retrieved:
        context.append("Authorized source excerpts:")
        context.extend(f"[{r['score']}] {r['text']}" for r in retrieved)
    context_text = " | ".join(context)

    try:
        answer = ai_tutor(question, mode, context_text)
    except Exception:  # noqa: BLE001 - AI is optional; fall back to canned guidance
        answer = None
    if answer:
        return jsonify({
            "mode": mode,
            "response": answer,
            "next_prompt": "What part of that explanation would you like to test or practise next?",
            "context": context_text,
            "retrieved_sources": retrieved,
            "ai_enabled": True,
        })
    if mode == "tutor":
        answer = (
            "Socratic tutor mode: I will guide you rather than reveal the final answer. Start by stating what you "
            "know, identify the first step you can justify, and then test that step against the problem."
        )
        next_prompt = "What definition, rule, formula, or assumption do you think applies first?"
    elif mode == "examiner":
        answer = (
            "Examiner mode: give your answer and reasoning. StudyPulse will use the response to identify gaps, "
            "misconceptions, and follow-up questions."
        )
        next_prompt = "State your answer in exam conditions, then give the shortest justification that proves it."
    else:
        answer = (
            "Explanation mode: break the concept into definition, mechanism, worked example, common mistake, and a "
            "quick self-check before moving on."
        )
        next_prompt = "Which part should be explained first: the definition, mechanism, example, or common mistake?"
    return jsonify({
        "mode": mode,
        "response": answer,
        "next_prompt": next_prompt,
        "context": context_text,
        "retrieved_sources": retrieved,
        "ai_enabled": False,
    })


@intelligence_bp.post("/assignments/analyze")
@login_required
@limiter.limit("30 per hour")
def assignment_analyze():
    data = request.get_json(silent=True) or {}
    text = str(data.get("text", "")).strip()[:20000]
    title = str(data.get("title", "Assignment"))[:180]
    if not text:
        return jsonify({"error": "Assignment text is required"}), 400
    try:
        ai_result = ai_assignment_analysis(text, title)
    except Exception:  # noqa: BLE001 - AI is optional; fall back to the heuristic
        ai_result = None

    if ai_result and isinstance(ai_result.get("requirements"), list):
        requirements = []
        for item in ai_result["requirements"][:80]:
            if isinstance(item, dict) and item.get("text"):
                requirements.append({
                    "text": str(item["text"])[:2000],
                    "marks": item.get("marks"),
                    "action": str(item.get("action", ""))[:120],
                    "evidence_needed": str(item.get("evidence_needed", ""))[:500],
                    "complete": False,
                })
        if AssignmentAnalysis.query.filter_by(user_id=g.current_user.id).count() >= 100:
            return jsonify({"error": "You can keep at most 100 assignment analyses. Delete old ones first."}), 400
        analysis = AssignmentAnalysis(
            user_id=g.current_user.id, title=title, source_text=text, requirements=requirements, coverage=0
        )
        db.session.add(analysis)
        db.session.commit()
        return jsonify({
            "id": analysis.id,
            "requirements": requirements,
            "coverage": 0,
            "checklist": requirements,
            "ambiguities": ai_result.get("ambiguities", []),
            "coverage_guidance": ai_result.get("coverage_guidance", ""),
            "ai_enabled": True,
        }), 201

    lines = [re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", x).strip() for x in text.splitlines() if x.strip()]
    requirements = []
    for line in lines[:80]:
        if len(line) > 12:
            marks = re.search(r"(?:\(|\[)?(\d{1,3})\s*(?:marks?|pts?|points?)", line, re.I)
            requirements.append({"text": line, "marks": int(marks.group(1)) if marks else None, "complete": False})
    if AssignmentAnalysis.query.filter_by(user_id=g.current_user.id).count() >= 100:
        return jsonify({"error": "You can keep at most 100 assignment analyses. Delete old ones first."}), 400
    analysis = AssignmentAnalysis(
        user_id=g.current_user.id, title=title, source_text=text, requirements=requirements, coverage=0
    )
    db.session.add(analysis)
    db.session.commit()
    return jsonify({
        "id": analysis.id,
        "requirements": requirements,
        "coverage": 0,
        "checklist": requirements,
        "ai_enabled": False,
    })


@intelligence_bp.patch("/assignments/<int:analysis_id>")
@login_required
def assignment_update(analysis_id):
    analysis = _owned(AssignmentAnalysis, analysis_id)
    if not analysis:
        return jsonify({"error": "Assignment analysis not found"}), 404
    data = request.get_json(silent=True) or {}
    items = data.get("requirements")
    if isinstance(items, list):
        items = items[:200]
        if len(json.dumps(items, default=str)) > 100_000:
            raise InputError("requirements payload is too large")
        analysis.requirements = items
        done = sum(1 for x in items if isinstance(x, dict) and x.get("complete"))
        analysis.coverage = round(done / max(1, len(items)) * 100, 1)
    db.session.commit()
    return jsonify({"id": analysis.id, "coverage": analysis.coverage, "requirements": analysis.requirements})


@intelligence_bp.post("/exam-simulations")
@login_required
def exam_sim():
    user = g.current_user
    data = request.get_json(silent=True) or {}
    unit_id = coerce_id(data.get("unit_id"))
    unit = None
    if unit_id not in (None, ""):
        unit = _owned_units_query(user.id).filter(Unit.id == _as_int(unit_id, "unit_id")).first()
        if not unit:
            return jsonify({"error": "Unit not found"}), 404
        topic_ids = [t.id for t in unit.topics]
    else:
        topic_ids = [t.id for t in _owned_topics_query(user.id).with_entities(Topic.id).all()]
    count = _as_int(data.get("question_count"), "question_count", default=20, lo=5, hi=100)
    ids = [
        q.id
        for q in Question.query.filter(Question.topic_id.in_(topic_ids or [-1]))
        .order_by(Question.quality_score.desc(), Question.id.asc())
        .limit(count)
        .all()
    ]
    if len(ids) < min(count, 5):
        return jsonify({"error": f"Not enough question-bank items to build a simulation. Available: {len(ids)}"}), 400
    simulation = ExamSimulation(
        user_id=user.id,
        unit_id=unit.id if unit else None,
        question_ids=ids,
        duration_minutes=_as_int(data.get("duration_minutes"), "duration_minutes", default=60, lo=10, hi=240),
    )
    db.session.add(simulation)
    db.session.commit()
    return jsonify({
        "simulation_id": simulation.id,
        "question_ids": ids,
        "duration_minutes": simulation.duration_minutes,
        "status": "created",
    }), 201


@intelligence_bp.get("/exam-simulations/<int:sim_id>")
@login_required
def exam_result(sim_id):
    sim = _owned(ExamSimulation, sim_id)
    if not sim:
        return jsonify({"error": "Simulation not found"}), 404
    return jsonify({
        "id": sim.id,
        "question_ids": sim.question_ids,
        "duration_minutes": sim.duration_minutes,
        "score": sim.score,
        "completed_at": sim.completed_at.isoformat() if sim.completed_at else None,
        "status": "completed" if sim.completed_at else "in_progress",
    })


@intelligence_bp.post("/exam-simulations/<int:sim_id>/complete")
@login_required
def complete_exam(sim_id):
    sim = _owned(ExamSimulation, sim_id)
    if not sim:
        return jsonify({"error": "Simulation not found"}), 404
    if sim.completed_at:
        return jsonify({"error": "Simulation already completed", "score": sim.score}), 409
    data = request.get_json(silent=True) or {}
    session_ids = data.get("quiz_session_ids") or []
    if not isinstance(session_ids, list) or not all(isinstance(i, int) for i in session_ids):
        raise InputError("quiz_session_ids must be a list of integers")
    sessions = QuizSession.query.filter(
        QuizSession.id.in_(session_ids or [-1]), QuizSession.user_id == g.current_user.id
    ).all()
    scores = [float(s.score) for s in sessions if s.score is not None]
    if not scores:
        return jsonify({"error": "Provide at least one completed quiz session with a score"}), 400
    sim.score = round(sum(scores) / len(scores), 2)
    sim.completed_at = utcnow()
    db.session.commit()
    return jsonify({
        "id": sim.id,
        "score": sim.score,
        "completed_at": sim.completed_at.isoformat(),
        "readiness": "strong" if sim.score >= 80 else "developing" if sim.score >= 60 else "needs_review",
    })


MAX_GROUPS_OWNED = 10
MAX_GROUP_MEMBERS = 50


@intelligence_bp.route("/groups", methods=["GET", "POST"])
@login_required
def groups():
    user = g.current_user
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        name, name_err = text_field(data.get("name", "Study Group"), 120)
        description, desc_err = text_field(data.get("description", ""), 1000)
        if name_err or desc_err or not name:
            return jsonify({"error": "Provide a group name (max 120 characters) and a description under 1000 characters."}), 400
        if StudyGroup.query.filter_by(owner_id=user.id).count() >= MAX_GROUPS_OWNED:
            return jsonify({"error": f"You can own at most {MAX_GROUPS_OWNED} study groups."}), 400
        group = StudyGroup(owner_id=user.id, name=name, description=description, invite_code=secrets.token_urlsafe(8))
        db.session.add(group)
        db.session.flush()
        db.session.add(StudyGroupMember(group_id=group.id, user_id=user.id, role="owner"))
        db.session.commit()
        return jsonify({"id": group.id, "invite_code": group.invite_code}), 201
    group_ids = [m.group_id for m in StudyGroupMember.query.filter_by(user_id=user.id).all()]
    rows = StudyGroup.query.filter(StudyGroup.id.in_(group_ids or [-1])).all()
    counts = dict(db.session.query(StudyGroupMember.group_id, db.func.count(StudyGroupMember.id))
                  .filter(StudyGroupMember.group_id.in_(group_ids or [-1])).group_by(StudyGroupMember.group_id).all())
    return jsonify({
        "groups": [
            {
                "id": x.id, "name": x.name, "description": x.description,
                "is_owner": x.owner_id == user.id, "member_count": counts.get(x.id, 0),
                # Only the owner sees the invite code, so it is not passed around by every member.
                "invite_code": x.invite_code if x.owner_id == user.id else None,
            }
            for x in rows
        ]
    })


def _owned_group_or_404(group_id):
    return StudyGroup.query.filter_by(id=group_id, owner_id=g.current_user.id).first()


@intelligence_bp.get("/groups/<int:group_id>/members")
@login_required
def group_members(group_id):
    if not StudyGroupMember.query.filter_by(group_id=group_id, user_id=g.current_user.id).first():
        return jsonify({"error": "Group not found."}), 404
    from app.models import User
    rows = (db.session.query(StudyGroupMember, User.name).join(User, User.id == StudyGroupMember.user_id)
            .filter(StudyGroupMember.group_id == group_id).order_by(StudyGroupMember.joined_at.asc()).all())
    return jsonify({"members": [{"user_id": m.user_id, "name": name, "role": m.role,
                                 "joined_at": m.joined_at.isoformat()} for m, name in rows]})


@intelligence_bp.post("/groups/<int:group_id>/leave")
@login_required
def leave_group(group_id):
    membership = StudyGroupMember.query.filter_by(group_id=group_id, user_id=g.current_user.id).first()
    if not membership:
        return jsonify({"error": "Group not found."}), 404
    group = db.session.get(StudyGroup, group_id)
    db.session.delete(membership)
    db.session.flush()
    if group and group.owner_id == g.current_user.id:
        successor = (StudyGroupMember.query.filter_by(group_id=group_id)
                     .order_by(StudyGroupMember.joined_at.asc()).first())
        if successor is None:
            db.session.delete(group)  # last member left: nothing to keep
        else:
            group.owner_id = successor.user_id
            successor.role = "owner"
    db.session.commit()
    return jsonify({"message": "You left the study group."})


@intelligence_bp.delete("/groups/<int:group_id>/members/<int:user_id>")
@login_required
def remove_group_member(group_id, user_id):
    group = _owned_group_or_404(group_id)
    if not group:
        return jsonify({"error": "Group not found."}), 404
    if user_id == g.current_user.id:
        return jsonify({"error": "Use 'leave' to leave your own group."}), 400
    membership = StudyGroupMember.query.filter_by(group_id=group_id, user_id=user_id).first()
    if not membership:
        return jsonify({"error": "Member not found."}), 404
    db.session.delete(membership)
    db.session.commit()
    return jsonify({"message": "Member removed."})


@intelligence_bp.post("/groups/<int:group_id>/rotate-invite")
@login_required
def rotate_group_invite(group_id):
    group = _owned_group_or_404(group_id)
    if not group:
        return jsonify({"error": "Group not found."}), 404
    group.invite_code = secrets.token_urlsafe(8)
    db.session.commit()
    return jsonify({"invite_code": group.invite_code})


@intelligence_bp.delete("/groups/<int:group_id>")
@login_required
def delete_group(group_id):
    group = _owned_group_or_404(group_id)
    if not group:
        return jsonify({"error": "Group not found."}), 404
    StudyGroupMember.query.filter_by(group_id=group.id).delete()
    db.session.delete(group)
    db.session.commit()
    return jsonify({"message": "Study group deleted."})


@intelligence_bp.post("/groups/join")
@login_required
@limiter.limit("20 per hour")
def join_group():
    code = str((request.get_json(silent=True) or {}).get("invite_code", ""))
    group = StudyGroup.query.filter_by(invite_code=code).first() if code else None
    if not group:
        return jsonify({"error": "Invalid invite code"}), 404
    if not StudyGroupMember.query.filter_by(group_id=group.id, user_id=g.current_user.id).first():
        if StudyGroupMember.query.filter_by(group_id=group.id).count() >= MAX_GROUP_MEMBERS:
            return jsonify({"error": "This study group is full."}), 400
        db.session.add(StudyGroupMember(group_id=group.id, user_id=g.current_user.id))
        db.session.commit()
    return jsonify({"message": "Joined study group", "group_id": group.id})


@intelligence_bp.get("/portfolio")
@login_required
def portfolio():
    rows = PortfolioItem.query.filter_by(user_id=g.current_user.id).order_by(PortfolioItem.created_at.desc()).all()
    return jsonify({
        "items": [
            {
                "id": x.id,
                "title": x.title,
                "item_type": x.item_type,
                "description": x.description,
                "skills": x.skills,
                "evidence_url": x.evidence_url,
            }
            for x in rows
        ]
    })


@intelligence_bp.post("/portfolio")
@login_required
def portfolio_add():
    data = request.get_json(silent=True) or {}
    evidence_url = str(data.get("evidence_url", "") or "").strip()[:500]
    # Only http(s) links: a stored "javascript:" / "data:" URL would become an
    # XSS vector the moment any client renders it as a clickable link.
    if evidence_url and not re.match(r"^https?://", evidence_url, re.I):
        raise InputError("evidence_url must start with http:// or https://")
    skills = data.get("skills", [])
    if not isinstance(skills, list):
        raise InputError("skills must be a list")
    skills = [str(s)[:60] for s in skills[:30]]
    if PortfolioItem.query.filter_by(user_id=g.current_user.id).count() >= 200:
        return jsonify({"error": "You can have at most 200 portfolio items."}), 400
    item = PortfolioItem(
        user_id=g.current_user.id,
        title=str(data.get("title", "Untitled"))[:180],
        item_type=str(data.get("item_type", "achievement"))[:50],
        description=str(data.get("description", ""))[:2000],
        evidence_url=evidence_url or None,
        skills=skills,
    )
    db.session.add(item)
    db.session.commit()
    return jsonify({"id": item.id}), 201


@intelligence_bp.get("/admin/review-queue")
@roles_required(Role.ADMIN, Role.SUPERADMIN)
def ai_review_queue():
    status = request.args.get("status", "open")
    rows = AIReviewItem.query.filter_by(status=status).order_by(AIReviewItem.created_at.desc()).limit(200).all()
    return jsonify({
        "items": [
            {
                "id": x.id,
                "review_type": x.review_type,
                "target_type": x.target_type,
                "target_id": x.target_id,
                "severity": x.severity,
                "reason": x.reason,
                "payload": x.payload,
                "status": x.status,
                "created_at": x.created_at.isoformat(),
                "reviewer_note": x.reviewer_note,
            }
            for x in rows
        ]
    })


@intelligence_bp.patch("/admin/review-queue/<int:item_id>")
@roles_required(Role.ADMIN, Role.SUPERADMIN)
def ai_review_update(item_id):
    item = db.session.get(AIReviewItem, item_id)
    if not item:
        return jsonify({"error": "Review item not found"}), 404
    data = request.get_json(silent=True) or {}
    status = str(data.get("status", item.status))
    if status not in {"open", "approved", "rejected", "needs_revision"}:
        return jsonify({"error": "Invalid review status"}), 400
    item.status = status
    item.reviewer_id = g.current_user.id
    item.reviewer_note = str(data.get("reviewer_note", ""))[:2000] or None
    item.reviewed_at = utcnow()
    db.session.commit()
    return jsonify({"id": item.id, "status": item.status, "reviewer_note": item.reviewer_note})


@intelligence_bp.get("/institution/dashboard")
@roles_required(Role.ADMIN, Role.SUPERADMIN)
def institution_dashboard():
    """Institution-wide analytics, computed with a fixed number of queries
    regardless of how many students exist (previously O(students x units))."""
    student_ids = [
        uid for (uid,) in db.session.query(User.id).filter(User.role == Role.STUDENT, User.is_active.is_(True)).all()
    ]
    completed = ScheduleEntry.query.filter_by(status="Completed").count()
    avg_mastery = db.session.query(func.avg(Topic.mastery_score)).scalar()

    counts = {}
    units_by_user = {}
    if student_ids:
        for uid, status, n in (
            db.session.query(ScheduleEntry.user_id, ScheduleEntry.status, func.count(ScheduleEntry.id))
            .filter(ScheduleEntry.user_id.in_(student_ids), ScheduleEntry.status.in_(("Pending", "Missed")))
            .group_by(ScheduleEntry.user_id, ScheduleEntry.status)
            .all()
        ):
            counts.setdefault(uid, {})[status] = n
        for unit in (
            Unit.query.join(Unit.semester)
            .options(joinedload(Unit.topics), joinedload(Unit.semester))
            .filter(Semester.user_id.in_(student_ids))
            .all()
        ):
            units_by_user.setdefault(unit.semester.user_id, []).append(unit)

    at_risk = 0
    for uid in student_ids:
        user_counts = counts.get(uid, {})
        pending, missed = user_counts.get("Pending", 0), user_counts.get("Missed", 0)
        if any(_risk(u, pending, missed)[1] == "high" for u in units_by_user.get(uid, [])):
            at_risk += 1
    return jsonify({
        "students": len(student_ids),
        "completed_sessions": completed,
        "average_mastery": round(float(avg_mastery or 0), 1),
        "at_risk_students": at_risk,
    })


@intelligence_bp.get("/security")
@login_required
def security_center():
    user = g.current_user
    events = (
        SecurityEvent.query.filter_by(user_id=user.id).order_by(SecurityEvent.created_at.desc()).limit(20).all()
    )
    return jsonify({
        "email_verified": user.email_verified,
        "two_factor_enabled": False,
        "active_token_version": user.token_version,
        "events": [
            {"event_type": e.event_type, "created_at": e.created_at.isoformat(), "ip_address": e.ip_address}
            for e in events
        ],
        "recommendations": [
            "Enable 2FA when configured",
            "Review active sessions regularly",
            "Keep recovery email current",
        ],
    })


_EXPORT_SKIP_COLUMN_PARTS = ("password", "token", "secret", "hash", "file_path", "storage_key", "stored_name", "raw_")


def _export_rows(query):
    """Serialise ORM rows generically but never include credentials, tokens or
    server-side file locations."""
    rows = []
    for row in query.all():
        rows.append({
            c.name: getattr(row, c.key if hasattr(row, c.key) else c.name, None)
            for c in row.__table__.columns
            if not any(part in c.name.lower() for part in _EXPORT_SKIP_COLUMN_PARTS)
        })
    return rows


@intelligence_bp.get("/export")
@login_required
@limiter.limit("10 per hour")
def export_data():
    """Subject-access / portability export: everything the app holds about the
    signed-in student, as JSON."""
    from app.models import (Semester, Unit, Topic, QuizSession, ScheduleEntry, AvailabilityWindow, UnavailablePeriod,
                            Notification, Subscription, Payment, IssueReport, DocumentUpload, ReportLog)
    from app.feature_models import EvidenceEvent, LearnerState, ReadinessSnapshot, ExamResult, PilotParticipant
    user = g.current_user
    uid = user.id
    owned_topics = (Topic.query.join(Unit, Topic.unit_id == Unit.id).join(Semester, Unit.semester_id == Semester.id)
                    .filter(Semester.user_id == uid))
    owned_units = Unit.query.join(Semester, Unit.semester_id == Semester.id).filter(Semester.user_id == uid)
    topic_ids = [t.id for t in owned_topics.all()]
    payload = {
        "exported_at": utcnow().isoformat(),
        "profile": user.to_dict(),
        "semesters": _export_rows(Semester.query.filter_by(user_id=uid)),
        "units": _export_rows(owned_units),
        "topics": _export_rows(owned_topics),
        "documents": _export_rows(DocumentUpload.query.filter(DocumentUpload.topic_id.in_(topic_ids or [-1]))),
        "quiz_sessions": _export_rows(QuizSession.query.filter_by(user_id=uid)),
        "schedule": _export_rows(ScheduleEntry.query.filter_by(user_id=uid)),
        "availability_windows": _export_rows(AvailabilityWindow.query.filter_by(user_id=uid)),
        "unavailable_periods": _export_rows(UnavailablePeriod.query.filter_by(user_id=uid)),
        "notifications": _export_rows(Notification.query.filter_by(user_id=uid)),
        "subscriptions": _export_rows(Subscription.query.filter_by(user_id=uid)),
        "payments": _export_rows(Payment.query.filter_by(user_id=uid)),
        "issue_reports": _export_rows(IssueReport.query.filter_by(user_id=uid)),
        "reports": _export_rows(ReportLog.query.filter_by(user_id=uid)),
        "evidence_events": _export_rows(EvidenceEvent.query.filter_by(user_id=uid)),
        "learner_states": _export_rows(LearnerState.query.filter_by(user_id=uid)),
        "readiness_snapshots": _export_rows(ReadinessSnapshot.query.filter_by(user_id=uid)),
        "exam_results": _export_rows(ExamResult.query.filter_by(user_id=uid)),
        "pilot_participation": _export_rows(PilotParticipant.query.filter_by(user_id=uid)),
        "goals": [_goal_dict(x) for x in AcademicGoal.query.filter_by(user_id=uid).all()],
        "portfolio": [
            {"title": x.title, "type": x.item_type, "description": x.description, "skills": x.skills}
            for x in PortfolioItem.query.filter_by(user_id=uid).all()
        ],
        "reviews": [
            {"topic_id": x.topic_id, "due_at": x.due_at.isoformat(), "interval_days": x.interval_days,
             "last_score": x.last_score}
            for x in ReviewItem.query.filter_by(user_id=uid).all()
        ],
        "study_groups": [
            {"group_id": m.group_id, "role": m.role, "joined_at": m.joined_at.isoformat()}
            for m in StudyGroupMember.query.filter_by(user_id=uid).all()
        ],
        "notes": "Uploaded document files and AI-generated questions are not included; their metadata is. "
                 "Payment records are retained for accounting even if the account is deleted.",
    }
    return Response(
        json.dumps(payload, default=str),
        mimetype="application/json",
        headers={"Content-Disposition": "attachment; filename=studypulse-data.json"},
    )


def _ics_escape(text):
    """Escape text per RFC 5545 section 3.3.11 so a topic name containing a
    comma, semicolon, backslash or newline cannot corrupt (or inject extra
    properties into) the calendar file."""
    return (
        str(text)
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
        .replace("\r", "\\n")
    )


@intelligence_bp.get("/calendar.ics")
@login_required
def calendar_ics():
    stamp = utcnow().strftime("%Y%m%dT%H%M%SZ")
    rows = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//StudyPulse//Adaptive Planner//EN"]
    entries = (
        ScheduleEntry.query.options(joinedload(ScheduleEntry.topic))
        .filter_by(user_id=g.current_user.id)
        .filter(ScheduleEntry.scheduled_date >= local_today())
        .order_by(ScheduleEntry.scheduled_date.asc())
        .limit(200)
        .all()
    )
    for entry in entries:
        begin = datetime.combine(entry.scheduled_date, entry.scheduled_start_time or datetime.min.time())
        finish = begin + timedelta(minutes=entry.duration_minutes or 45)
        rows += [
            "BEGIN:VEVENT",
            f"UID:studypulse-{entry.id}@studypulse",
            f"DTSTAMP:{stamp}",
            f"DTSTART:{begin.strftime('%Y%m%dT%H%M%S')}",
            f"DTEND:{finish.strftime('%Y%m%dT%H%M%S')}",
            f"SUMMARY:{_ics_escape('StudyPulse - ' + (entry.topic.topic_name if entry.topic else 'Study'))}",
            "END:VEVENT",
        ]
    rows.append("END:VCALENDAR")
    return Response(
        "\r\n".join(rows) + "\r\n",
        mimetype="text/calendar",
        headers={"Content-Disposition": "attachment; filename=studypulse.ics"},
    )

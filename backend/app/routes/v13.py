"""Public V13 decision-engine APIs.

These endpoints expose learner state, readiness, exam blueprints, mock exams,
what-if planning, academic debt and the evidence-backed activity queue.
"""
from flask import Blueprint, jsonify, request, g
from app.utils.validators import coerce_id
from app.extensions import db, limiter
from app.services import mock_exam_service
from app.models import Unit, Semester, Topic, Question
from app.feature_models import (LearnerState, AcademicDebt, ReadinessSnapshot,
    ExamBlueprint, MockExam, MockExamAttempt, WhatIfScenario, ActivityRecommendation,
    QuestionProvenance, ContentArtifact, CurriculumGap, ResourceQuality, Concept, ConceptEdge, Program, AcademicObjective, AIReviewItem)
from app.services.v13_engine import (update_learner_state, rebuild_academic_debt,
    build_exam_blueprint, compute_readiness, create_mock_exam, readiness_projection,
    update_confidence_calibration, grounded_copilot)
from app.services.decision_engine import recompute_priorities
from app.utils.auth_utils import login_required, admin_required
from app.utils.time_utils import utcnow

v13_bp = Blueprint("v13", __name__, url_prefix="/api/v13")


def owned_unit(unit_id):
    return Unit.query.join(Semester).filter(Unit.id == unit_id, Semester.user_id == g.current_user.id).first()


def owned_topic(topic_id):
    return Topic.query.join(Unit).join(Semester).filter(Topic.id == topic_id, Semester.user_id == g.current_user.id).first()


@v13_bp.get("/learner-state")
@login_required
def learner_state():
    topics = Topic.query.join(Unit).join(Semester).filter(Semester.user_id == g.current_user.id).all()
    states = [update_learner_state(g.current_user.id, t.id, commit=False) for t in topics]
    db.session.commit()
    return jsonify({"model_version": "v13.0", "states": [{
        "topic_id": s.topic_id, "mastery_estimate": s.mastery_estimate,
        "uncertainty": s.uncertainty, "retention_estimate": s.retention_estimate,
        "confidence_bias": s.confidence_bias, "recent_accuracy": s.recent_accuracy,
        "recent_speed": s.recent_speed, "attempt_count": s.attempt_count,
        "updated_at": s.updated_at.isoformat(),
    } for s in states if s]})


@v13_bp.post("/learner-state/<int:topic_id>/calibrate")
@login_required
def calibrate(topic_id):
    if not owned_topic(topic_id):
        return jsonify({"error": "Topic not found."}), 404
    data = request.get_json(silent=True) or {}
    try:
        rating, observed = int(data["confidence_rating"]), float(data["observed_score"])
    except (KeyError, TypeError, ValueError):
        return jsonify({"error": "confidence_rating and observed_score are required."}), 400
    if rating < 1 or rating > 5 or observed < 0 or observed > 100:
        return jsonify({"error": "Confidence must be 1-5 and observed score 0-100."}), 400
    row = update_confidence_calibration(g.current_user.id, topic_id, rating, observed)
    return jsonify({"id": row.id, "bias": row.bias}), 201


@v13_bp.get("/academic-debt")
@login_required
def academic_debt():
    rows = rebuild_academic_debt(g.current_user.id)
    return jsonify({"items": [{"topic_id": x.topic_id, "debt_score": x.debt_score,
        "missed_minutes": x.missed_minutes, "missed_activities": x.missed_activities,
        "recovery_priority": x.recovery_priority, "status": x.status} for x in rows]})


@v13_bp.get("/readiness/<int:unit_id>")
@login_required
def readiness(unit_id):
    if not owned_unit(unit_id):
        return jsonify({"error": "Unit not found."}), 404
    from app.services import pilot_service as ps
    row = compute_readiness(g.current_user.id, unit_id)
    return jsonify({"interpretation": ps.READINESS_NOTE, "calibration": ps.calibration_status(),
        "unit_id": unit_id, "readiness_score": row.readiness_score,
        "confidence": row.confidence, "gaps": row.gaps, "limitations": row.limitations,
        "evidence": row.evidence, "calculated_at": row.calculated_at.isoformat()})


@v13_bp.get("/readiness/<int:unit_id>/what-if")
@login_required
def what_if(unit_id):
    if not owned_unit(unit_id):
        return jsonify({"error": "Unit not found."}), 404
    try:
        minutes = max(0, int(request.args.get("extra_minutes", 0)))
        target = request.args.get("target_score", type=float)
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid projection parameters."}), 400
    projection = readiness_projection(g.current_user.id, unit_id, minutes, target)
    scenario = WhatIfScenario(user_id=g.current_user.id, name="Ad-hoc projection",
                              assumptions={"extra_minutes": minutes, "target_score": target},
                              baseline={"readiness": projection["baseline"]},
                              projection=projection, limitations=projection["limitations"])
    db.session.add(scenario); db.session.commit()
    from app.services import pilot_service as ps
    return jsonify({"scenario_id": scenario.id, **projection, "interpretation": ps.READINESS_NOTE, "calibration": ps.calibration_status()})


@v13_bp.post("/exam-blueprint/<int:unit_id>/build")
@login_required
def blueprint(unit_id):
    if not owned_unit(unit_id):
        return jsonify({"error": "Unit not found."}), 404
    row = build_exam_blueprint(unit_id)
    return jsonify({"id": row.id, "source_count": row.source_count,
        "observed_evidence": row.observed_evidence, "inferred_patterns": row.inferred_patterns,
        "confidence": row.confidence, "limitations": row.limitations}), 201


@v13_bp.get("/exam-blueprint/<int:unit_id>")
@login_required
def get_blueprint(unit_id):
    if not owned_unit(unit_id):
        return jsonify({"error": "Unit not found."}), 404
    row = ExamBlueprint.query.filter_by(unit_id=unit_id).order_by(ExamBlueprint.created_at.desc()).first()
    if not row:
        row = build_exam_blueprint(unit_id)
    return jsonify({"id": row.id, "source_count": row.source_count, "date_from": row.date_from.isoformat() if row.date_from else None,
        "date_to": row.date_to.isoformat() if row.date_to else None, "observed_evidence": row.observed_evidence,
        "inferred_patterns": row.inferred_patterns, "confidence": row.confidence, "limitations": row.limitations})


@v13_bp.post("/mock-exams")
@login_required
@limiter.limit("30 per hour")
def create_mock():
    data = request.get_json(silent=True) or {}
    unit_id = coerce_id(data.get("unit_id"))
    if not owned_unit(unit_id):
        return jsonify({"error": "Unit not found."}), 404
    mode = data.get("mode", "personalized")
    if mode not in mock_exam_service.MODES:
        return jsonify({"error": "Invalid mock mode."}), 400
    try:
        duration = int(data.get("duration_minutes", 60))
        count = int(data.get("count", 20))
    except (TypeError, ValueError):
        return jsonify({"error": "duration_minutes and count must be whole numbers."}), 400
    if not 5 <= duration <= 300 or not 1 <= count <= 100:
        return jsonify({"error": "duration_minutes must be 5-300 and count 1-100."}), 400
    try:
        exam = create_mock_exam(g.current_user.id, unit_id, mode, duration, count)
    except mock_exam_service.MockExamError as exc:
        return jsonify({"error": str(exc)}), exc.status
    return jsonify({"id": exam.id, "unit_id": exam.unit_id, "mode": exam.mode,
        "duration_minutes": exam.duration_minutes, "question_count": len(exam.question_ids or []),
        "question_ids": exam.question_ids, "status": exam.status}), 201


@v13_bp.get("/mock-exams")
@login_required
def list_mock_exams():
    exams = MockExam.query.filter_by(user_id=g.current_user.id).order_by(MockExam.created_at.desc()).limit(50).all()
    best = {}
    for att in MockExamAttempt.query.filter(MockExamAttempt.user_id == g.current_user.id,
                                            MockExamAttempt.score.isnot(None)).all():
        best[att.mock_exam_id] = max(best.get(att.mock_exam_id, 0.0), float(att.score))
    return jsonify({"exams": [{"id": e.id, "unit_id": e.unit_id, "mode": e.mode, "status": e.status,
        "duration_minutes": e.duration_minutes, "question_count": len(e.question_ids or []),
        "best_score": best.get(e.id), "created_at": e.created_at.isoformat()} for e in exams]})


def _owned_attempt(attempt_id, lock=False):
    q = MockExamAttempt.query.filter_by(id=attempt_id, user_id=g.current_user.id)
    return (q.with_for_update() if lock else q).first()


def _attempt_view(attempt, exam):
    questions = mock_exam_service.exam_questions(exam)
    return {"attempt_id": attempt.id, "exam_id": exam.id, "status": attempt.status,
            "started_at": attempt.started_at.isoformat(), "duration_minutes": exam.duration_minutes,
            "remaining_seconds": mock_exam_service.remaining_seconds(attempt, exam) if attempt.status == "in_progress" else 0,
            "answers": attempt.answers or {}, "questions": [mock_exam_service.question_payload(q) for q in questions]}


@v13_bp.post("/mock-exams/<int:exam_id>/attempt")
@login_required
def start_attempt(exam_id):
    exam = MockExam.query.filter_by(id=exam_id, user_id=g.current_user.id).first()
    if not exam:
        return jsonify({"error": "Mock exam not found."}), 404
    # Resume an unfinished attempt rather than starting a second clock.
    open_attempt = (MockExamAttempt.query.filter_by(mock_exam_id=exam.id, user_id=g.current_user.id, status="in_progress")
                    .order_by(MockExamAttempt.started_at.desc()).first())
    if open_attempt and utcnow() <= mock_exam_service.deadline(open_attempt, exam):
        return jsonify(_attempt_view(open_attempt, exam)), 200
    if open_attempt:
        mock_exam_service.finalize_attempt(open_attempt, exam)   # time ran out while away: close it out
    attempt = MockExamAttempt(mock_exam_id=exam.id, user_id=g.current_user.id)
    db.session.add(attempt); db.session.commit()
    return jsonify(_attempt_view(attempt, exam)), 201


@v13_bp.get("/mock-exams/attempts/<int:attempt_id>")
@login_required
def get_attempt(attempt_id):
    attempt = _owned_attempt(attempt_id)
    if not attempt:
        return jsonify({"error": "Attempt not found."}), 404
    exam = db.session.get(MockExam, attempt.mock_exam_id)
    view = _attempt_view(attempt, exam)
    if attempt.status != "in_progress":
        view["score"] = attempt.score
    return jsonify(view)


@v13_bp.patch("/mock-exams/attempts/<int:attempt_id>")
@login_required
def autosave_attempt(attempt_id):
    attempt = _owned_attempt(attempt_id, lock=True)
    if not attempt or attempt.status != "in_progress":
        return jsonify({"error": "Attempt is not available."}), 404
    exam = db.session.get(MockExam, attempt.mock_exam_id)
    if utcnow() > mock_exam_service.deadline(attempt, exam):
        return jsonify({"error": "Time is up. Your saved answers will be marked when you submit.", "expired": True}), 409
    data = request.get_json(silent=True) or {}
    try:
        cleaned = mock_exam_service.clean_answers(data.get("answers"), exam)
    except mock_exam_service.MockExamError as exc:
        return jsonify({"error": str(exc)}), exc.status
    attempt.answers = {**(attempt.answers or {}), **cleaned}
    attempt.autosave_version += 1
    attempt.elapsed_seconds = max(0, int((utcnow() - attempt.started_at).total_seconds()))
    db.session.commit()
    return jsonify({"saved": True, "autosave_version": attempt.autosave_version, "elapsed_seconds": attempt.elapsed_seconds,
                    "remaining_seconds": mock_exam_service.remaining_seconds(attempt, exam)})


@v13_bp.post("/mock-exams/attempts/<int:attempt_id>/submit")
@login_required
def submit_attempt(attempt_id):
    attempt = _owned_attempt(attempt_id, lock=True)       # row lock: two submits cannot both grade
    if not attempt or attempt.status != "in_progress":
        return jsonify({"error": "Attempt is not available."}), 404
    exam = db.session.get(MockExam, attempt.mock_exam_id)
    data = request.get_json(silent=True) or {}
    if "answers" in data and utcnow() <= mock_exam_service.deadline(attempt, exam):
        try:       # final answers sent with the submit are honoured only while time remains
            attempt.answers = {**(attempt.answers or {}), **mock_exam_service.clean_answers(data["answers"], exam)}
        except mock_exam_service.MockExamError as exc:
            return jsonify({"error": str(exc)}), exc.status
    try:
        result = mock_exam_service.finalize_attempt(attempt, exam)
    except mock_exam_service.MockExamError as exc:
        return jsonify({"error": str(exc)}), exc.status
    try:
        from app.routes.schedule import regenerate_schedule_for_user
        regenerate_schedule_for_user(g.current_user)
    except Exception:  # noqa: BLE001 - the plan refresh must never fail a submitted exam
        db.session.rollback()
    return jsonify(result)


@v13_bp.get("/activity-queue")
@login_required
def activity_queue():
    rows = recompute_priorities(g.current_user, persist=True)
    output = []
    for r in rows[:30]:
        output.append({"topic_id": r["topic_id"], "topic_name": r["topic_name"], "priority": r["level"],
            "score": r["score"], "action": r["recommended_action"], "estimated_minutes": r["estimated_minutes"],
            "why": r["reasons"], "success_criteria": "Complete the recommended activity and produce new evidence."})
    return jsonify({"engine_version": "v13.0", "activities": output})


@v13_bp.get("/curriculum-gaps/<int:unit_id>")
@login_required
def curriculum_gaps(unit_id):
    if not owned_unit(unit_id):
        return jsonify({"error": "Unit not found."}), 404
    topics = Topic.query.filter_by(unit_id=unit_id).all()
    gaps = []
    for t in topics:
        questions = Question.query.filter_by(topic_id=t.id).count()
        artifacts = ContentArtifact.query.filter_by(topic_id=t.id).count()
        if artifacts == 0:
            gaps.append({"topic_id": t.id, "gap_type": "missing_resource", "description": "No V13 content artifact is registered for this topic.", "severity": 0.8})
        if questions < 5:
            gaps.append({"topic_id": t.id, "gap_type": "weak_assessment_coverage", "description": f"Only {questions} question(s) are available.", "severity": 0.6})
    return jsonify({"unit_id": unit_id, "gaps": gaps})


@v13_bp.get("/knowledge-graph")
@login_required
def knowledge_graph():
    topics = Topic.query.join(Unit).join(Semester).filter(Semester.user_id == g.current_user.id).all()
    topic_ids = [t.id for t in topics]
    concepts = Concept.query.filter(Concept.topic_id.in_(topic_ids)).all() if topic_ids else []
    concept_ids = {c.id for c in concepts}
    edges = ConceptEdge.query.filter(ConceptEdge.from_concept_id.in_(concept_ids), ConceptEdge.to_concept_id.in_(concept_ids)).all() if concept_ids else []
    topic_by_id = {t.id: t for t in topics}
    concept_by_id = {c.id: c for c in concepts}
    nodes = [{"id": f"topic:{t.id}", "type": "topic", "topic_id": t.id, "unit_id": t.unit_id, "label": t.topic_name, "mastery": float(t.mastery_score or 0)} for t in topics]
    nodes.extend({"id": f"concept:{c.id}", "type": "concept", "topic_id": c.topic_id, "unit_id": topic_by_id[c.topic_id].unit_id,
                  "label": c.title, "importance": c.importance} for c in concepts)
    out_edges, hints = [], []
    for e in edges:
        shared = (e.evidence or {}).get("shared_terms")
        out_edges.append({"from": f"concept:{e.from_concept_id}", "to": f"concept:{e.to_concept_id}", "relation": e.relation,
                          "confidence": e.confidence, "shared_terms": shared, "method": (e.evidence or {}).get("method")})
        if e.relation == "related_across_units":
            ca, cb = concept_by_id[e.from_concept_id], concept_by_id[e.to_concept_id]
            ta, tb = topic_by_id[ca.topic_id], topic_by_id[cb.topic_id]
            weak, strong = (ta, tb) if (ta.mastery_score or 0) < (tb.mastery_score or 0) else (tb, ta)
            if (weak.mastery_score or 0) < 50 and (strong.mastery_score or 0) >= 70:
                hints.append({"weak_topic": weak.topic_name, "strong_topic": strong.topic_name, "shared_terms": shared,
                              "confidence": e.confidence,
                              "text": f"'{weak.topic_name}' is weak ({weak.mastery_score:.0f}%) but shares ideas ({', '.join((shared or [])[:3])}) with "
                                      f"'{strong.topic_name}', which you know well ({strong.mastery_score:.0f}%). Revise it by linking the two."})
    hints.sort(key=lambda h: -h["confidence"])
    return jsonify({"version": "v13.0", "linker": "TCCL (TF-IDF cross-unit concept linker)", "nodes": nodes, "edges": out_edges,
                    "study_hints": hints[:5],
                    "limitations": [] if concepts else ["Concept-level evidence has not yet been extracted from the learner's materials."]})


@v13_bp.post("/knowledge-graph/refresh")
@login_required
def refresh_knowledge_graph():
    from app.services.v13_engine import link_user_concepts
    links = link_user_concepts(g.current_user.id)
    return jsonify({"links_created": len(links), "method": "TCCL"})


@v13_bp.post("/copilot")
@login_required
@limiter.limit("60 per hour")
def copilot():
    data = request.get_json(silent=True) or {}
    question = str(data.get("question") or "").strip()
    if not question or len(question) > 6000:
        return jsonify({"error": "question is required and must be <= 6000 characters."}), 400
    mode = str(data.get("mode") or "tutor").lower()
    if mode not in {"tutor", "explain", "quiz", "summarise", "summarize", "revise"}:
        mode = "tutor"
    topic_id = coerce_id(data.get("topic_id"))
    if topic_id is not None and not owned_topic(topic_id):
        return jsonify({"error": "Topic not found."}), 404
    result = grounded_copilot(g.current_user.id, question, topic_id=topic_id, mode=mode)
    return jsonify(result)


@v13_bp.get("/programs")
@login_required
def programs():
    rows = Program.query.order_by(Program.name.asc()).all()
    return jsonify({"programs": [{"id": p.id, "name": p.name, "code": p.code, "level": p.level, "institution_name": p.institution_name} for p in rows]})


@v13_bp.post("/programs")
@admin_required
def create_program():
    data = request.get_json(silent=True) or {}
    name = str(data.get("name") or "").strip()
    if not name:
        return jsonify({"error": "Program name is required."}), 400
    row = Program(institution_name=str(data.get("institution_name") or "")[:180] or None, name=name[:180], code=str(data.get("code") or "")[:80] or None, level=str(data.get("level") or "")[:60] or None, metadata_json=data.get("metadata") if isinstance(data.get("metadata"), dict) else {})
    db.session.add(row); db.session.commit()
    return jsonify({"id": row.id, "name": row.name, "code": row.code, "level": row.level}), 201


@v13_bp.get("/objectives/<int:unit_id>")
@login_required
def objectives(unit_id):
    if not owned_unit(unit_id):
        return jsonify({"error": "Unit not found."}), 404
    rows = AcademicObjective.query.filter_by(unit_id=unit_id).order_by(AcademicObjective.id.asc()).all()
    return jsonify({"objectives": [{"id": x.id, "title": x.title, "description": x.description, "status": x.status, "confidence": x.confidence, "source_type": x.source_type} for x in rows]})


OBJECTIVE_STATUSES = {"UNVERIFIED", "IN_PROGRESS", "ACHIEVED", "DROPPED"}


def _owned_objective(objective_id):
    row = db.session.get(AcademicObjective, objective_id)
    return row if row and owned_unit(row.unit_id) else None


@v13_bp.patch("/objectives/item/<int:objective_id>")
@login_required
def update_objective(objective_id):
    row = _owned_objective(objective_id)
    if not row:
        return jsonify({"error": "Objective not found."}), 404
    data = request.get_json(silent=True) or {}
    if "status" in data:
        status = str(data["status"]).upper()
        if status not in OBJECTIVE_STATUSES:
            return jsonify({"error": f"status must be one of {', '.join(sorted(OBJECTIVE_STATUSES))}."}), 400
        row.status = status
    if "title" in data:
        title = data["title"].strip() if isinstance(data["title"], str) else ""
        if not title or len(title) > 220:
            return jsonify({"error": "Title is required (max 220 characters)."}), 400
        row.title = title
    if "description" in data:
        row.description = (str(data["description"])[:4000] or None) if data["description"] is not None else None
    db.session.commit()
    return jsonify({"id": row.id, "title": row.title, "status": row.status})


@v13_bp.delete("/objectives/item/<int:objective_id>")
@login_required
def delete_objective(objective_id):
    row = _owned_objective(objective_id)
    if not row:
        return jsonify({"error": "Objective not found."}), 404
    db.session.delete(row); db.session.commit()
    return jsonify({"message": "Objective deleted."})


@v13_bp.post("/objectives/<int:unit_id>")
@login_required
def create_objective(unit_id):
    if not owned_unit(unit_id):
        return jsonify({"error": "Unit not found."}), 404
    data=request.get_json(silent=True) or {}
    title=str(data.get("title") or "").strip()
    if not title:
        return jsonify({"error": "Objective title is required."}), 400
    try:
        confidence_value = float(data.get("confidence", 0.8))
    except (TypeError, ValueError):
        return jsonify({"error": "confidence must be a number between 0 and 1."}), 400
    if confidence_value != confidence_value:
        return jsonify({"error": "confidence must be a number between 0 and 1."}), 400
    status = str(data.get("status") or "UNVERIFIED").upper()
    if status not in OBJECTIVE_STATUSES:
        return jsonify({"error": f"status must be one of {', '.join(sorted(OBJECTIVE_STATUSES))}."}), 400
    if AcademicObjective.query.filter_by(unit_id=unit_id).count() >= 100:
        return jsonify({"error": "A unit can have at most 100 objectives."}), 400
    row=AcademicObjective(unit_id=unit_id,title=title[:220],description=str(data.get("description") or "")[:4000] or None,source_type="student",confidence=max(0,min(1,confidence_value)),status=status)
    db.session.add(row); db.session.commit()
    return jsonify({"id":row.id,"title":row.title,"status":row.status,"confidence":row.confidence}),201


@v13_bp.get("/admin/review-queue")
@admin_required
def review_queue():
    rows = AIReviewItem.query.filter_by(status="open").order_by(AIReviewItem.created_at.asc()).limit(100).all()
    return jsonify({"items": [{"id":x.id,"review_type":x.review_type,"target_type":x.target_type,"target_id":x.target_id,"severity":x.severity,"reason":x.reason,"payload":x.payload} for x in rows]})


@v13_bp.post("/admin/review-queue/<int:item_id>")
@admin_required
def review_item(item_id):
    row=db.session.get(AIReviewItem, item_id)
    if not row:
        return jsonify({"error":"Review item not found."}),404
    data=request.get_json(silent=True) or {}
    decision=str(data.get("decision") or "").lower()
    if decision not in {"approve","reject","needs_review"}:
        return jsonify({"error":"decision must be approve, reject, or needs_review."}),400
    row.status="approved" if decision=="approve" else "rejected" if decision=="reject" else "open"
    row.reviewer_id=g.current_user.id
    row.reviewed_at=utcnow()
    db.session.commit()
    return jsonify({"id":row.id,"status":row.status}),200

@v13_bp.get("/health")
def v13_health():
    """Non-authenticated readiness probe for the V13 subsystem.

    It reports database reachability and whether the V13 core tables exist;
    it never exposes student data.
    """
    try:
        from sqlalchemy import inspect
        tables = set(inspect(db.engine).get_table_names())
        required = {"evidence_events", "priority_decisions", "learner_states", "readiness_snapshots", "mock_exams"}
        missing = sorted(required - tables)
        return jsonify({"status": "ok" if not missing else "degraded", "version": "v13.0", "missing_tables": missing}), 200 if not missing else 503
    except Exception as exc:
        return jsonify({"status": "unavailable", "version": "v13.0", "error": "V13 subsystem unavailable"}), 503

import random
from datetime import date, datetime
from app.utils.time_utils import utcnow
from flask import Blueprint, request, jsonify, g, current_app
from app.extensions import db, limiter
from app.models import Topic, Unit, Semester, Question, QuizSession, Response, ScheduleEntry, SystemSetting
from app.utils.auth_utils import login_required
from app.services.fuzzy_grader import grade_answer, score_quiz
from app.services.entitlements import has_active_access
from app.services.notifications import notify
from app.services.email_service import send_event_email
from app.services import maintenance as maintenance_service
from app.feature_models import ReviewItem, EvidenceEvent, Misconception
from datetime import timedelta

quiz_bp = Blueprint("quiz", __name__, url_prefix="/api/quiz")


def _get_owned_topic(topic_id):
    return Topic.query.join(Unit).join(Semester).filter(Topic.id == topic_id, Semester.user_id == g.current_user.id).first()


def _adaptive_sort(questions, mastery):
    """Fuzzy-inspired deterministic difficulty bias without ML."""
    rank = {"Easy": 0, "Medium": 1, "Hard": 2}
    if mastery < 40:
        return sorted(questions, key=lambda q: (rank.get(q.difficulty_level, 1), -float(q.quality_score or 0)))
    if mastery >= 80:
        return sorted(questions, key=lambda q: (-rank.get(q.difficulty_level, 1), -float(q.quality_score or 0)))
    return sorted(questions, key=lambda q: (abs(rank.get(q.difficulty_level, 1)-1), -float(q.quality_score or 0)))


@quiz_bp.get("/topics/<int:topic_id>/start")
@login_required
@limiter.limit("20 per hour")
def start_quiz(topic_id):
    if not maintenance_service.is_feature_enabled("quiz_taking_enabled"):
        return jsonify({"error": "Quizzes are temporarily paused for maintenance. Please try again later."}), 503

    topic = _get_owned_topic(topic_id)
    if not topic:
        return jsonify({"error": "Topic not found."}), 404
    if not topic.questions:
        return jsonify({"error": "No questions are available for this topic yet. Upload notes first."}), 400
    if len(topic.questions) < 10:
        return jsonify({"error": "At least 10 questions are required before a quiz can start. Upload more study material."}), 400

    try:
        requested = int(request.args.get("count", current_app.config["MAX_QUIZ_QUESTIONS"]))
    except (TypeError, ValueError):
        requested = current_app.config["MAX_QUIZ_QUESTIONS"]
    if requested < 10:
        return jsonify({"error": "A quiz must contain at least 10 questions."}), 400
    requested = min(requested, current_app.config.get("MAX_QUIZ_QUESTIONS_CAP", 50), len(topic.questions))

    pool = list(topic.questions)
    if not has_active_access(g.current_user):
        # Multiple-choice/adaptive mode is a premium enhancement; free users
        # still get the core free-text question experience.
        pool = [q for q in pool if q.question_type != "multiple_choice"]
    if len(pool) < 10:
        return jsonify({"error": "Your available quiz bank has fewer than 10 questions. Add more material or upgrade for the full question set.", "upgrade_required": not has_active_access(g.current_user)}), 400

    # Shuffle first, then apply a stable fuzzy-inspired sort so ties retain
    # variety while the mastery-dependent bias still controls selection.
    random.shuffle(pool)
    pool = _adaptive_sort(pool, float(topic.mastery_score or 0))
    selected = pool[:requested]

    session = QuizSession(topic_id=topic.id, user_id=g.current_user.id, quiz_started_at=utcnow(), score=None, question_ids=[q.id for q in selected])
    db.session.add(session)
    db.session.commit()

    return jsonify({
        "topic_id": topic.id,
        "quiz_session_id": session.id,
        "quiz_started_at": session.quiz_started_at.isoformat(),
        "questions": [{
            "id": q.id, "question_text": q.question_text, "question_type": q.question_type,
            "beyond_notes": str(q.source_excerpt or "").startswith("BEYOND YOUR NOTES"),
            **({"options": q.options or []} if q.question_type == "multiple_choice" else {}),
        } for q in selected],
    }), 200


@quiz_bp.post("/topics/<int:topic_id>/submit")
@login_required
@limiter.limit("30 per hour")
def submit_quiz(topic_id):
    topic = _get_owned_topic(topic_id)
    if not topic:
        return jsonify({"error": "Topic not found."}), 404

    data = request.get_json(silent=True) or {}
    answers = data.get("answers") or []
    confidence = data.get("confidence_rating")
    quiz_session_id = data.get("quiz_session_id")
    if not answers:
        return jsonify({"error": "No answers submitted."}), 400

    if not quiz_session_id:
        return jsonify({"error": "A valid quiz session is required."}), 400
    try:
        sid = int(quiz_session_id)
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid quiz session."}), 400
    # Row lock: two simultaneous submits of one session serialise, so only the first grades it.
    session = (QuizSession.query.filter_by(id=sid, user_id=g.current_user.id, topic_id=topic.id)
               .with_for_update().first())
    if not session or session.score is not None:
        return jsonify({"error": "Quiz session is invalid, already submitted, or expired."}), 400
    started = session.quiz_started_at or session.session_date
    if started and utcnow() - started > timedelta(hours=6):
        return jsonify({"error": "Quiz session is invalid, already submitted, or expired."}), 400
    selected_ids = [int(qid) for qid in (session.question_ids or [])]
    submitted_ids = [a.get("question_id") for a in answers]
    if any(not isinstance(qid, int) for qid in submitted_ids) or len(submitted_ids) != len(set(submitted_ids)):
        return jsonify({"error": "Each quiz question must be answered exactly once."}), 400
    if set(submitted_ids) != set(selected_ids):
        return jsonify({"error": "Submitted questions do not match this quiz attempt."}), 400
    questions = {q.id: q for q in Question.query.filter(Question.id.in_(selected_ids), Question.topic_id == topic.id).all()}
    if set(questions) != set(selected_ids):
        return jsonify({"error": "One or more quiz questions are no longer available."}), 409
    pairs, valid_answers = [], []
    for a in answers:
        q = questions.get(a.get("question_id"))
        pairs.append((a.get("answer", ""), q.correct_answer, list(q.alternative_answers or []), q.rubric or None))
        valid_answers.append((q, a.get("answer", "")))

    result = score_quiz(pairs)
    # Borderline written answers get a meaning-based second opinion when AI is configured.
    from app.services import semantic_service
    from app.services.fuzzy_grader import aggregate_percentage
    # The second opinion is asked about the reference the student came closest to.
    judge_pairs = [(p[0], r.get("matched_text", p[1])) for p, r in zip(pairs, result["results"])]
    refined = semantic_service.refine_results([q.question_text for q, _ in valid_answers], judge_pairs, result["results"])
    if refined is not result["results"]:
        result = {"percentage": aggregate_percentage(refined), "results": refined}
    previous_mastery = float(topic.mastery_score or 0)

    session.score = result["percentage"]
    session.confidence_rating = confidence if isinstance(confidence, int) and 1 <= confidence <= 5 else None

    # V13: persist assessment evidence independently of the mutable mastery field.
    db.session.add(EvidenceEvent(
        user_id=g.current_user.id, topic_id=topic.id, unit_id=topic.unit_id,
        event_type="quiz_result", source_type="quiz_session", source_id=session.id,
        value=float(result["percentage"]), confidence=(float(confidence) if isinstance(confidence, int) else None),
        payload={"question_count": len(selected_ids), "correct_count": sum(1 for x in result["results"] if x["is_correct"])},
        occurred_at=utcnow(),
    ))
    if session.quiz_started_at:
        session.time_taken_seconds = max(0, int((utcnow() - session.quiz_started_at).total_seconds()))

    for (q, ans), graded in zip(valid_answers, result["results"]):
        db.session.add(Response(quiz_session_id=session.id, question_id=q.id, student_answer=ans,
                                is_correct=graded["is_correct"], match_confidence=graded["confidence"]))
        if not graded["is_correct"]:
            concept_key = (getattr(q, "concept_key", None) or f"question:{q.id}")[:160]
            misconception = Misconception.query.filter_by(
                user_id=g.current_user.id, topic_id=topic.id, concept_key=concept_key
            ).first()
            if misconception:
                misconception.evidence_count += 1
                misconception.severity = min(1.0, float(misconception.severity or 0.5) + 0.1)
                misconception.last_seen_at = utcnow()
                misconception.resolved_at = None
            else:
                db.session.add(Misconception(
                    user_id=g.current_user.id, topic_id=topic.id, concept_key=concept_key,
                    description=(getattr(q, "concept_key", None) or "Repeated incorrect response; semantic concept not yet established."),
                    severity=0.5, metadata_json={"question_id": q.id},
                ))

    if session.quiz_started_at is None:
        session.time_taken_seconds = None
    topic.last_studied = utcnow()
    db.session.flush()
    # ONE mastery number: DWRM+RAM over all evidence (difficulty, recency, volume, forgetting).
    # update_learner_state keeps Topic.mastery_score identical to the learner-state estimate.
    from app.services.v13_engine import update_learner_state
    update_learner_state(g.current_user.id, topic.id, commit=False)
    review = ReviewItem.query.filter_by(user_id=g.current_user.id, topic_id=topic.id).first()
    if not review:
        review = ReviewItem(user_id=g.current_user.id, topic_id=topic.id)
        db.session.add(review)
    score=float(result["percentage"])
    if score >= 85:
        review.interval_days=max(2, round((review.interval_days or 1) * max(review.ease or 2.5, 2.5) * 1.3))
        review.ease=min(3.0, float(review.ease or 2.5) + 0.1)
    elif score >= 70:
        review.interval_days=max(1, round((review.interval_days or 1) * 1.4))
    else:
        review.interval_days=1
        review.ease=max(1.3, float(review.ease or 2.5) - 0.2)
    review.repetitions=(review.repetitions or 0)+1
    review.last_score=score
    review.due_at=utcnow()+timedelta(days=review.interval_days)
    db.session.commit()

    new_mastery = float(topic.mastery_score or 0)
    if previous_mastery - new_mastery >= 15:
        notify(g.current_user.id, f"Mastery for '{topic.topic_name}' dropped by {previous_mastery - new_mastery:.0f} points. Consider extra revision.", "mastery_drop", email_event_key=f"mastery-drop-{session.id}")

    send_event_email(
        g.current_user, "quiz_completed", f"Quiz completed: {topic.topic_name}",
        f"You completed the {topic.topic_name} quiz and scored {result['percentage']:.0f}%. Your study plan will use this result to guide future revision.",
        category="progress", event_key=f"quiz-completed-{session.id}",
    )

    from app.routes.schedule import regenerate_schedule_for_user
    regenerate_schedule_for_user(g.current_user)

    return jsonify({
        "message": "Quiz submitted.", "score": result["percentage"], "mastery_score": float(topic.mastery_score),
        "time_taken_seconds": session.time_taken_seconds,
        "results": [{"question_id": q.id, "question_text": q.question_text, "correct_answer": q.correct_answer,
                     "student_answer": ans, **graded} for (q, ans), graded in zip(valid_answers, result["results"])],
    }), 200


@quiz_bp.get("/history/<int:session_id>")
@login_required
def quiz_history_detail(session_id):
    session = QuizSession.query.filter_by(id=session_id, user_id=g.current_user.id).first()
    if not session or session.score is None:
        return jsonify({"error": "Quiz session not found."}), 404
    return jsonify({"session": session.as_dict(), "responses": [r.as_dict() for r in session.responses]}), 200


@quiz_bp.get("/topics/<int:topic_id>/history")
@login_required
def quiz_history_for_topic(topic_id):
    topic = _get_owned_topic(topic_id)
    if not topic:
        return jsonify({"error": "Topic not found."}), 404
    sessions = (QuizSession.query.filter_by(topic_id=topic.id, user_id=g.current_user.id)
                .filter(QuizSession.score.isnot(None))
                .order_by(QuizSession.session_date.desc()).all())
    return jsonify({"sessions": [s.as_dict() for s in sessions]}), 200


@quiz_bp.put("/questions/<int:question_id>/alternatives")
@login_required
def set_alternative_answers(question_id):
    """Let a student record other correct wordings for a question made from THEIR notes.

    Two different answers can both be right ("a primary key uniquely identifies each row" and
    "the column that makes every record distinct").  The grader checks all of them and keeps the best match.
    """
    q = (Question.query.join(Topic, Question.topic_id == Topic.id).join(Unit, Topic.unit_id == Unit.id)
         .join(Semester, Unit.semester_id == Semester.id)
         .filter(Question.id == question_id, Semester.user_id == g.current_user.id).first())
    if not q:
        return jsonify({"error": "Question not found."}), 404
    data = request.get_json(silent=True) or {}
    raw = data.get("alternatives")
    if not isinstance(raw, list):
        return jsonify({"error": "alternatives must be a list of answers."}), 400
    cleaned, seen = [], {str(q.correct_answer).strip().lower()}
    for item in raw:
        text = str(item or "").strip()
        if not text or len(text) > 400 or text.lower() in seen:
            continue
        seen.add(text.lower())
        cleaned.append(text)
    if len(cleaned) > 5:
        return jsonify({"error": "At most 5 alternative answers per question."}), 400
    q.alternative_answers = cleaned
    db.session.commit()
    return jsonify({"question_id": q.id, "alternatives": cleaned}), 200


@quiz_bp.put("/questions/<int:question_id>/rubric")
@login_required
def set_rubric(question_id):
    """Attach (or clear) a marking rubric on a question made from the student's own notes.

    Body: {"rubric": [{"id", "weight", "keywords": ["term" | ["alt", "alt"]], "required_any": [], "feedback"}]}
    Send {"rubric": null} to remove it.
    """
    from app.services.rubric_grader import validate_rubric
    q = (Question.query.join(Topic, Question.topic_id == Topic.id).join(Unit, Topic.unit_id == Unit.id)
         .join(Semester, Unit.semester_id == Semester.id)
         .filter(Question.id == question_id, Semester.user_id == g.current_user.id).first())
    if not q:
        return jsonify({"error": "Question not found."}), 404
    data = request.get_json(silent=True) or {}
    if data.get("rubric") is None:
        q.rubric = None
        db.session.commit()
        return jsonify({"question_id": q.id, "rubric": None}), 200
    cleaned, error = validate_rubric(data.get("rubric"))
    if error:
        return jsonify({"error": error}), 400
    q.rubric = cleaned
    db.session.commit()
    return jsonify({"question_id": q.id, "rubric": cleaned}), 200


def _owned_question(question_id):
    return (Question.query.join(Topic, Question.topic_id == Topic.id).join(Unit, Topic.unit_id == Unit.id)
            .join(Semester, Unit.semester_id == Semester.id)
            .filter(Question.id == question_id, Semester.user_id == g.current_user.id).first())


@quiz_bp.get("/topics/<int:topic_id>/questions")
@login_required
def list_topic_questions(topic_id):
    """The student's own questions for a topic, with the accepted alternatives and rubric they have set."""
    topic = _get_owned_topic(topic_id)
    if not topic:
        return jsonify({"error": "Topic not found."}), 404
    page = max(1, request.args.get("page", 1, type=int))
    size = min(100, max(1, request.args.get("page_size", 50, type=int)))
    base = Question.query.filter_by(topic_id=topic.id).order_by(Question.id)
    total = base.count()
    rows = base.offset((page - 1) * size).limit(size).all()
    return jsonify({"total": total, "page": page, "page_size": size, "questions": [
        {"id": q.id, "question_text": q.question_text, "question_type": q.question_type, "correct_answer": q.correct_answer,
         "difficulty_level": q.difficulty_level, "alternative_answers": list(q.alternative_answers or []), "rubric": q.rubric or None}
        for q in rows]})


@quiz_bp.post("/questions/<int:question_id>/grade-preview")
@login_required
def grade_preview(question_id):
    """Try an answer against a question's marking WITHOUT recording anything, so a rubric can be tested before it is relied on.
    Optional body fields `alternatives` and `rubric` test unsaved changes."""
    from app.services.rubric_grader import validate_rubric
    q = _owned_question(question_id)
    if not q:
        return jsonify({"error": "Question not found."}), 404
    data = request.get_json(silent=True) or {}
    answer = str(data.get("answer") or "")[:4000]
    alternatives = data["alternatives"] if isinstance(data.get("alternatives"), list) else list(q.alternative_answers or [])
    alternatives = [str(a).strip() for a in alternatives if str(a).strip()][:5]
    rubric = q.rubric or None
    if "rubric" in data:
        if data["rubric"] is None:
            rubric = None
        else:
            rubric, error = validate_rubric(data["rubric"])
            if error:
                return jsonify({"error": error}), 400
    graded = grade_answer(answer, q.correct_answer, alternatives, rubric)
    return jsonify({"result": graded, "recorded": False})

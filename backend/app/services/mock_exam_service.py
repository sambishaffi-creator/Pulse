"""Mock exams: question selection, timed attempts, grading, and learner-model feedback."""
import math
import random
import re
from collections import defaultdict
from datetime import timedelta

from app.extensions import db
from app.feature_models import EvidenceEvent, LearnerState, MockExam, MockExamAttempt, QuestionProvenance
from app.models import Question, Topic, Unit
from app.services.fuzzy_grader import grade_answer, BORDERLINE_HIGH, BORDERLINE_LOW
from app.utils.time_utils import utcnow

GRACE_SECONDS = 30            # network/clock slack after the nominal end time
MAX_ANSWER_CHARS = 5000
MODES = {"authentic-only", "personalized", "adaptive"}


class MockExamError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _unit_questions(unit_id):
    rows = Question.query.join(Topic, Question.topic_id == Topic.id).filter(Topic.unit_id == unit_id).all()
    validated = [q for q in rows if (q.validation_status or "validated") == "validated"]
    return validated or rows


def _quotas(weights, total):
    """Largest-remainder allocation of `total` slots across topics by weight."""
    s = sum(weights.values()) or 1.0
    raw = {k: total * w / s for k, w in weights.items()}
    base = {k: int(math.floor(v)) for k, v in raw.items()}
    left = total - sum(base.values())
    for k in sorted(raw, key=lambda k: raw[k] - base[k], reverse=True)[:left]:
        base[k] += 1
    return base


def select_questions(user_id, unit_id, mode, count, rng=None):
    rng = rng or random.Random()
    questions = _unit_questions(unit_id)
    if mode == "authentic-only":
        ids = [q.id for q in questions]
        authentic = {p.question_id for p in QuestionProvenance.query.filter(
            QuestionProvenance.question_id.in_(ids or [-1]), QuestionProvenance.authenticity.in_(("AUTHENTIC", "STUDENT_SUBMITTED"))).all()}
        questions = [q for q in questions if q.id in authentic]
        if not questions:
            raise MockExamError("This unit has no past-paper questions yet. Submit a past paper in the Exam Lab, "
                                "or try personalized mode.")
    if not questions:
        raise MockExamError("This unit has no questions yet. Upload study material first.")

    by_topic = defaultdict(list)
    for q in questions:
        by_topic[q.topic_id].append(q)
    states = {s.topic_id: s for s in LearnerState.query.filter_by(user_id=user_id).all()}

    def weakness(tid):
        s = states.get(tid)
        return 100.0 - (float(s.mastery_estimate) if s else 0.0)

    if mode == "adaptive":
        weights = {tid: (weakness(tid) + 5.0) ** 2 for tid in by_topic}      # strongly favour weak topics
    elif mode == "personalized":
        weights = {tid: weakness(tid) + 25.0 for tid in by_topic}             # favour weak topics, keep coverage
    else:
        weights = {tid: float(len(qs)) for tid, qs in by_topic.items()}      # authentic: mirror the paper's spread
    count = max(1, min(count, len(questions)))
    quotas = _quotas(weights, count)
    chosen, spare = [], []
    for tid, qs in by_topic.items():
        pool = qs[:]
        rng.shuffle(pool)
        take = min(quotas.get(tid, 0), len(pool))
        chosen.extend(pool[:take])
        spare.extend(pool[take:])
    rng.shuffle(spare)
    chosen.extend(spare[:count - len(chosen)])      # top up where a topic had too few questions
    rng.shuffle(chosen)
    return chosen[:count]


def create_mock_exam(user_id, unit_id, mode="personalized", duration_minutes=60, count=20, rng=None):
    from app.services.v13_engine import build_exam_blueprint
    if mode not in MODES:
        raise MockExamError("Invalid mock mode.")
    questions = select_questions(user_id, unit_id, mode, count, rng)
    blueprint = build_exam_blueprint(unit_id, commit=False)
    if blueprint:
        db.session.flush()
    exam = MockExam(user_id=user_id, unit_id=unit_id, mode=mode, duration_minutes=duration_minutes,
                    total_marks=float(len(questions)), question_ids=[q.id for q in questions],
                    blueprint_id=blueprint.id if blueprint else None)
    db.session.add(exam)
    db.session.commit()
    return exam


def deadline(attempt, exam):
    return attempt.started_at + timedelta(minutes=exam.duration_minutes, seconds=GRACE_SECONDS)


def remaining_seconds(attempt, exam, now=None):
    now = now or utcnow()
    nominal_end = attempt.started_at + timedelta(minutes=exam.duration_minutes)
    return max(0, int((nominal_end - now).total_seconds()))


def question_payload(q):
    """What a student may see BEFORE submitting: never the answer or its source."""
    return {"id": q.id, "topic_id": q.topic_id, "type": q.question_type, "text": q.question_text,
            "options": q.options if q.question_type == "multiple_choice" else None, "difficulty": q.difficulty_level}


def exam_questions(exam):
    by_id = {q.id: q for q in Question.query.filter(Question.id.in_(exam.question_ids or [])).all()}
    return [by_id[i] for i in (exam.question_ids or []) if i in by_id]


def clean_answers(raw, exam):
    """Validate an autosave/submit payload; unknown question ids are rejected."""
    if not isinstance(raw, dict):
        raise MockExamError("answers must be an object.")
    allowed = {str(i) for i in (exam.question_ids or [])}
    cleaned = {}
    for key, value in raw.items():
        if str(key) not in allowed:
            raise MockExamError("answers contain a question that is not part of this exam.")
        if value is None:
            continue
        if not isinstance(value, str):
            raise MockExamError("each answer must be text.")
        cleaned[str(key)] = value[:MAX_ANSWER_CHARS]
    return cleaned


def _letter_to_option(q, answer):
    """Multiple-choice answers may arrive as the option text or as A-D."""
    opts = q.options or []
    m = re.fullmatch(r"\s*([A-Da-d])[\).:]?\s*", answer or "")
    if m and opts:
        idx = ord(m.group(1).upper()) - 65
        if idx < len(opts):
            return str(opts[idx])
    return answer


def grade_question(q, answer, budget=None):
    answer = (answer or "").strip()
    if not answer:
        return {"is_correct": False, "confidence": 0.0, "uncertain": False}
    if q.question_type == "multiple_choice":
        given = _letter_to_option(q, answer).strip().lower()
        correct = str(q.correct_answer or "").strip().lower()
        right = given == correct
        return {"is_correct": right, "confidence": 1.0 if right else 0.0, "uncertain": False}
    graded = grade_answer(answer, q.correct_answer or "", list(q.alternative_answers or []), q.rubric or None)
    # Written answers are marked by an approximate matcher. Close calls are flagged so
    # the student is told to compare with the expected answer instead of trusting the mark.
    result = {"is_correct": graded["is_correct"], "confidence": graded["confidence"],
              "uncertain": BORDERLINE_LOW <= graded["confidence"] < BORDERLINE_HIGH, "method": "words"}
    if result["uncertain"]:
        # Borderline for the word matcher: let the AI judge (when configured) compare the meaning.
        from app.services import semantic_service
        budget = budget or semantic_service.JudgeBudget()
        verdict = semantic_service.judge_answer(q.question_text, graded.get("matched_text") or q.correct_answer or "", answer) if budget.take() else None
        if verdict:
            result = semantic_service.apply_judge(result, verdict)
    return result


def finalize_attempt(attempt, exam, now=None):
    """Grade, persist, and feed the result into the learner model. Caller loads the
    attempt with a row lock; this is a no-op if it was already submitted."""
    from app.services.v13_engine import update_learner_state
    now = now or utcnow()
    if attempt.status != "in_progress":
        raise MockExamError("Attempt is not available.", 404)
    timed_out = now > deadline(attempt, exam)
    answers = attempt.answers or {}
    questions = exam_questions(exam)
    per_topic = defaultdict(lambda: [0, 0])
    results = []
    from app.services.semantic_service import JudgeBudget
    judge_budget = JudgeBudget()
    for q in questions:
        graded = grade_question(q, answers.get(str(q.id), ""), judge_budget)
        per_topic[q.topic_id][1] += 1
        per_topic[q.topic_id][0] += 1 if graded["is_correct"] else 0
        results.append({"question_id": q.id, "topic_id": q.topic_id, "question_text": q.question_text,
                        "student_answer": answers.get(str(q.id), ""), "correct_answer": q.correct_answer, **graded})
    correct = sum(1 for r in results if r["is_correct"])
    attempt.elapsed_seconds = max(0, int((min(now, deadline(attempt, exam)) - attempt.started_at).total_seconds()))
    attempt.score = round(100.0 * correct / len(questions), 2) if questions else 0.0
    attempt.submitted_at = now
    attempt.status = "expired" if timed_out else "submitted"
    exam.status = "completed"
    # Each topic's accuracy becomes assessment evidence, exactly like a quiz result.
    for topic_id, (ok, total) in per_topic.items():
        topic = db.session.get(Topic, topic_id)
        db.session.add(EvidenceEvent(
            user_id=attempt.user_id, topic_id=topic_id, unit_id=topic.unit_id if topic else exam.unit_id,
            event_type="mock_exam_result", source_type="mock_exam", source_id=attempt.id,
            value=round(100.0 * ok / total, 2), confidence=min(1.0, total / 10),
            payload={"question_count": total, "correct_count": ok, "mock_exam_id": exam.id}, occurred_at=now))
    db.session.flush()
    for topic_id in per_topic:
        update_learner_state(attempt.user_id, topic_id, commit=False)
    db.session.commit()
    return {"score": attempt.score, "correct": correct, "question_count": len(questions),
            "elapsed_seconds": attempt.elapsed_seconds, "timed_out": timed_out,
            "topics": {str(t): {"correct": c, "total": n} for t, (c, n) in per_topic.items()}, "results": results}

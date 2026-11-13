import time
from datetime import date, datetime
from app.utils.time_utils import utcnow, local_today, local_now
from flask import Blueprint, request, jsonify, g, current_app
from app.extensions import db, limiter
from app.models import Unit, Semester, Topic, ScheduleEntry, SystemSetting, AvailabilityWindow, UnavailablePeriod, NoteSection, PDFUpload
from app.feature_models import SourceFragment, AIReviewItem, KnowledgeNode
from app.utils.auth_utils import login_required
from app.services.scheduler import generate_timetable_for_units, generate_timetable_from_availability
from app.services.notifications import notify
from app.services.email_service import send_event_email
from app.services.ai_service import session_objective, session_environment
from app.services.decision_engine import latest_priorities, recompute_priorities
from app.feature_models import SessionEvent, ActivityRecommendation


def _current_threshold():
    setting = db.session.get(SystemSetting, "mastery_threshold")
    return float(setting.value) if setting else 70.0

schedule_bp = Blueprint("schedule", __name__, url_prefix="/api/schedule")


def _active_units_with_topics(user_id):
    return Unit.query.join(Semester).filter(Semester.user_id == user_id, Unit.exam_date >= local_today()).all()


def _next_batch_number(user_id):
    last = ScheduleEntry.query.filter_by(user_id=user_id).order_by(ScheduleEntry.generation_batch.desc()).first()
    return (last.generation_batch + 1) if last else 1


def _topic_inputs(user_id):
    units = _active_units_with_topics(user_id)
    priorities = latest_priorities(user_id, [t.id for u in units for t in u.topics])
    # Recompute when a topic has no persisted V13 decision yet.
    if len(priorities) < sum(len(u.topics) for u in units):
        user = db.session.get(__import__("app.models", fromlist=["User"]).User, user_id)
        if user:
            recompute_priorities(user, persist=True)
            priorities = latest_priorities(user_id, [t.id for u in units for t in u.topics])
    return units, [{
        "topic_id": t.id, "topic_name": t.topic_name, "unit_id": u.id,
        "mastery": float(t.mastery_score or 0), "exam_date": u.exam_date,
        "difficulty_level": u.difficulty_level,
        "priority_score": float(priorities[t.id].score) if t.id in priorities else 0.0,
    } for u in units for t in u.topics]


def _build_entries(user):
    units, topic_inputs = _topic_inputs(user.id)
    if not topic_inputs:
        return [], units
    threshold = _current_threshold()
    windows = AvailabilityWindow.query.filter_by(user_id=user.id).all()
    if windows:
        now = local_now()
        blackouts = UnavailablePeriod.query.filter(
            UnavailablePeriod.user_id == user.id,
            UnavailablePeriod.end_datetime >= now,
        ).all()
        window_dicts = [{
            "day_of_week": w.day_of_week, "start_time": w.start_time, "end_time": w.end_time,
            "break_start_time": w.break_start_time, "break_end_time": w.break_end_time,
        } for w in windows]
        blackout_dicts = [{"start_datetime": b.start_datetime, "end_datetime": b.end_datetime} for b in blackouts]
        entries = generate_timetable_from_availability(
            topic_inputs, window_dicts, blackout_dicts,
            session_minutes=int(user.max_study_session_minutes or 45), weeks=1, mastery_threshold=threshold,
        )
    else:
        entries = generate_timetable_for_units(
            topic_inputs, float(user.study_hours_per_day or 2.0), mastery_threshold=threshold,
        )
    return entries, units


def regenerate_schedule_for_user(user):
    """Shared regeneration path used by manual generation and post-quiz adaptation."""
    from app.services.v13_engine import refresh_user_mastery
    refresh_user_mastery(user.id)          # forgetting changes mastery with time; plan on today's numbers
    recompute_priorities(user, persist=True)
    entries, units = _build_entries(user)
    topic_by_id = {t.id: t for u in units for t in u.topics}
    ScheduleEntry.query.filter_by(user_id=user.id, status="Pending").delete()
    batch = _next_batch_number(user.id)

    # Exact content allocation: choose a source section/chunk for every session
    # instead of merely rotating section titles. The deterministic scorer is the
    # authority; an optional LLM can then turn that allocation into a precise
    # objective/action/success check.
    section_map = {}
    for topic_id in {e["topic_id"] for e in entries}:
        sections = (NoteSection.query.join(PDFUpload)
                    .filter(PDFUpload.topic_id == topic_id)
                    .order_by(NoteSection.order_index.asc()).all())
        section_map[topic_id] = sections

    prior_scores = {}
    for topic_id in section_map:
        from app.models import QuizSession
        last = (QuizSession.query.filter_by(user_id=user.id, topic_id=topic_id)
                .filter(QuizSession.score.isnot(None))
                .order_by(QuizSession.session_date.desc()).first())
        prior_scores[topic_id] = float(last.score) if last and last.score is not None else None

    # AI refinement is a per-session network call; cap total time spent so a
    # large timetable cannot outlive the web worker's request timeout.
    ai_deadline = time.monotonic() + 20
    section_use = {sid: 0 for sections in section_map.values() for sid in [x.id for x in sections]}
    for e in entries:
        topic_id = e["topic_id"]
        topic = topic_by_id.get(topic_id)
        sections = section_map.get(topic_id, [])
        section = None
        if sections:
            # Prefer sections with lower mastery relevance/repetition and enough
            # text to support the session. A later section is preferred only when
            # previous sections have already been allocated equally.
            def score(sec):
                length = max(0, sec.end_offset - sec.start_offset)
                return (section_use.get(sec.id, 0) * 100000) + (0 if length >= 180 else 5000) + sec.order_index
            section = min(sections, key=score)
            section_use[section.id] += 1

        start_offset = end_offset = None
        objective = action = success_check = reason = None
        ai_planned = False
        ai_confidence = None
        chunk_text = ""
        environment_plan = {"summary": [], "explanations": [], "examples": [], "common_mistakes": [], "self_check": []}
        # Performance-driven deterministic activity type; it applies to every
        # session, including topics with no uploaded material (previously these
        # variables were only bound inside the "has source text" branch below,
        # so generating a timetable for a topic without notes raised
        # UnboundLocalError).
        mastery = float(topic.mastery_score or 0) if topic else 0
        recent = prior_scores.get(topic_id)
        if mastery < 50 or (recent is not None and recent < 55):
            activity_type = "read_explain"
        elif mastery < 75 or (recent is not None and recent < 75):
            activity_type = "retrieval_practice"
        elif mastery < 90:
            activity_type = "worked_example"
        else:
            activity_type = "problem_solving"
        if section and section.pdf_upload and section.pdf_upload.extracted_content:
            raw = section.pdf_upload.extracted_content.raw_text or ""
            section_text = raw[section.start_offset:section.end_offset]
            # Allocate a bounded chunk so a 45-minute session never implicitly
            # means "read the entire chapter". The chunk is deterministic and
            # advances through the selected section across repeated allocations.
            words = section_text.split()
            target_words = max(90, int((e["duration_minutes"] / 45.0) * 180))
            chunk_index = section_use[section.id] - 1
            start_word = min(len(words), chunk_index * target_words)
            chosen_words = words[start_word:start_word + target_words]
            if chosen_words:
                prefix = " ".join(words[:start_word])
                chunk = " ".join(chosen_words)
                start_offset = section.start_offset + (len(prefix) + (1 if prefix else 0))
                end_offset = start_offset + len(chunk)
            else:
                start_offset, end_offset = section.start_offset, section.end_offset

            chunk_text = raw[start_offset:end_offset] if start_offset is not None else section_text
            objective = f"Study {section.title}: understand the key concepts covered in the allocated material."
            action = "Read and annotate the allocated material, then recall the main ideas without looking."
            success_check = "Explain the allocated material in your own words and answer the follow-up quiz."
            reason = "Selected from the student's source material with progressive, non-repeating allocation."
            if topic and time.monotonic() < ai_deadline:
                try:
                    ai = session_environment(topic.topic_name, section.title, chunk_text, float(topic.mastery_score or 0), topic.unit.difficulty_level if topic.unit else "Medium", prior_scores.get(topic_id))
                    if ai:
                        objective, action, success_check = ai["objective"], ai["action"], ai["success_check"]
                        activity_type = ai.get("activity_type") or "read_explain"
                        ai_confidence = ai.get("confidence")
                        environment_plan = {k: ai.get(k, []) for k in ["summary","explanations","examples","common_mistakes","self_check"]}
                        ai_planned = True
                        reason += " AI refined the objective and learning environment from the exact source excerpt and current mastery context."
                except Exception:
                    pass

        if not environment_plan["summary"] and section and chunk_text:
            environment_plan["summary"]=[x.strip() for x in chunk_text.split("\n") if x.strip()][:4]
            environment_plan["explanations"]=environment_plan["summary"][:3]
            environment_plan["examples"]=[f"Inspect and explain this source statement: {x}" for x in environment_plan["summary"][:2]]
            environment_plan["self_check"]=[f"Can you explain: {x}?" for x in environment_plan["summary"][:3]]
        if topic and objective:
            node=KnowledgeNode.query.filter_by(user_id=user.id,topic_id=topic.id).first()
            if not node:
                node=KnowledgeNode(user_id=user.id,topic_id=topic.id,name=topic.topic_name,mastery=float(topic.mastery_score or 0))
                db.session.add(node)
            node.learning_objective=objective[:2000]
            node.mastery=float(topic.mastery_score or 0)

        entry_obj=ScheduleEntry(
            user_id=user.id, topic_id=topic_id, scheduled_date=e["scheduled_date"],
            scheduled_start_time=e.get("scheduled_start_time"), duration_minutes=e["duration_minutes"],
            status="Pending", generation_batch=batch, allocated_section_id=section.id if section else None,
            allocated_start_offset=start_offset, allocated_end_offset=end_offset,
            study_objective=objective, study_action=action, success_check=success_check,
            allocation_reason=reason, ai_planned=ai_planned, activity_type=activity_type, ai_confidence=ai_confidence, environment_plan=environment_plan,
            scheduling_rationale=e.get("rationale"),
        )
        db.session.add(entry_obj)
        db.session.flush()
        if ai_planned and ai_confidence is not None and ai_confidence < 0.72:
            db.session.add(AIReviewItem(user_id=user.id, review_type="session_environment", target_type="schedule_entry", target_id=entry_obj.id, severity="medium", reason="AI session environment had low grounding confidence.", payload={"topic_id":topic_id,"section_id":section.id if section else None,"confidence":ai_confidence,"source_excerpt":chunk_text[:4000] if section else ""}))
    db.session.commit()
    try:
        send_event_email(user, "study_plan_generated", "Your study plan was updated", f"StudyPulse generated a new adaptive timetable with {len(entries)} scheduled session(s).", event_key=f"study-plan-batch-{user.id}-{batch}")
    except Exception:
        pass
    return len(entries)


@schedule_bp.post("/generate")
@login_required
@limiter.limit("30 per hour")
def generate_schedule():
    user = g.current_user
    _, topic_inputs = _topic_inputs(user.id)
    if not topic_inputs:
        return jsonify({"error": "Create at least one unit with topics before generating a timetable."}), 400
    count = regenerate_schedule_for_user(user)
    if count == 0 and AvailabilityWindow.query.filter_by(user_id=user.id).count():
        return jsonify({"error": "No usable availability slots were found. Add longer windows or remove conflicting blackout periods."}), 400
    return jsonify({"message": f"Timetable generated with {count} session(s)."}), 201


@schedule_bp.get("")
@login_required
def get_schedule():
    entries = (ScheduleEntry.query.filter_by(user_id=g.current_user.id)
               .order_by(ScheduleEntry.scheduled_date.asc(), ScheduleEntry.scheduled_start_time.asc()).all())
    return jsonify({"schedule": [e.as_dict() for e in entries]}), 200


@schedule_bp.get("/<int:entry_id>")
@login_required
def get_schedule_entry(entry_id):
    entry = ScheduleEntry.query.filter_by(id=entry_id, user_id=g.current_user.id).first()
    if not entry:
        return jsonify({"error": "Scheduled session not found."}), 404
    payload = entry.as_dict()
    section = entry.allocated_section
    if section and section.pdf_upload and section.pdf_upload.extracted_content:
        text = section.pdf_upload.extracted_content.raw_text or ""
        start = entry.allocated_start_offset if entry.allocated_start_offset is not None else section.start_offset
        end = entry.allocated_end_offset if entry.allocated_end_offset is not None else section.end_offset
        payload["allocated_section"] = {
            **section.as_dict(),
            "text": text[start:end],
            "full_section_text": text[section.start_offset:section.end_offset],
        }
    return jsonify({"entry": payload}), 200


@schedule_bp.get("/<int:entry_id>/summary")
@login_required
def session_summary(entry_id):
    entry = _owned_entry(entry_id)
    if not entry:
        return jsonify({"error": "Scheduled session not found."}), 404
    section = entry.allocated_section
    if not section or not section.pdf_upload or not section.pdf_upload.extracted_content:
        return jsonify({"title": None, "key_points": []}), 200
    text = section.pdf_upload.extracted_content.raw_text[section.start_offset:section.end_offset]
    from app.services.question_engine import _split_sentences, score_candidate_quality
    sentences = _split_sentences(text)
    candidates = []
    total = max(1, len(sentences))
    for idx, sentence in enumerate(sentences):
        words = sentence.split()
        if 7 <= len(words) <= 35:
            candidates.append((score_candidate_quality({
                "sentence": sentence, "question_text": sentence, "position_ratio": idx / total
            }), sentence.strip()))
    candidates.sort(key=lambda x: x[0], reverse=True)
    points = []
    for _, sentence in candidates:
        if sentence and sentence not in points:
            points.append(sentence.rstrip(".!?"))
        if len(points) >= 5:
            break
    env = entry.environment_plan or {}
    # Always provide a useful learning environment, even when AI is unavailable.
    explanations = list(env.get("explanations") or [])
    examples = list(env.get("examples") or [])
    mistakes = list(env.get("common_mistakes") or [])
    self_check = list(env.get("self_check") or [])
    if not explanations:
        explanations = [f"Key idea: {x}" for x in points[:3]]
    if not examples:
        examples = [f"Source example to inspect: {x}" for x in points[:2]]
    if not self_check:
        self_check = [f"Can you explain this in your own words: {x}?" for x in points[:3]]
    # Real-life examples and extra facts from the AI's general knowledge (outside the student's notes).
    # Made once per session and saved, so opening the page again does not use more of the AI quota.
    enrichment = env.get("enrichment")
    if enrichment is None and entry.status in ("InProgress", "Completed") \
            and current_app.config.get("AI_ENRICH_SESSION_SUMMARY", True):
        try:
            from app.services import ai_service
            if ai_service.enabled():
                enrichment = ai_service.session_enrichment(entry.topic.topic_name if entry.topic else "", section.title, text)
                if enrichment:
                    entry.environment_plan = {**env, "enrichment": enrichment}
                    db.session.commit()
        except Exception as exc:
            db.session.rollback()
            current_app.logger.warning("[summary] enrichment skipped for session %s: %s", entry_id, exc)
            enrichment = None
    # Surface a few validated question-bank items as additional practice.
    from app.models import Question
    practice = Question.query.filter_by(topic_id=entry.topic_id).filter(Question.validation_status == "validated").order_by(Question.quality_score.desc()).limit(3).all()
    return jsonify({
        "title": section.title, "key_points": points,
        "objective": entry.study_objective, "action": entry.study_action, "success_check": entry.success_check,
        "activity_type": entry.activity_type, "ai_planned": bool(entry.ai_planned), "ai_confidence": float(entry.ai_confidence) if entry.ai_confidence is not None else None,
        "explanations": explanations[:5], "examples": examples[:5], "common_mistakes": mistakes[:5], "self_check": self_check[:5],
        "practice_questions": [{"id":q.id,"question_text":q.question_text,"difficulty":q.difficulty,"bloom_level":q.bloom_level} for q in practice],
        "enrichment": ({**enrichment, "label": "Beyond your notes: AI general knowledge. Check important facts against your course materials."}
                       if enrichment else None),
    }), 200


@schedule_bp.get("/history")
@login_required
def get_schedule_history():
    entries = ScheduleEntry.query.filter_by(user_id=g.current_user.id).all()
    history = {}
    for e in entries:
        history.setdefault(e.generation_batch, {})
        topic_name = e.topic.topic_name if e.topic else f"Topic {e.topic_id}"
        history[e.generation_batch][topic_name] = history[e.generation_batch].get(topic_name, 0) + 1
    return jsonify({"history": history}), 200


def _owned_entry(entry_id):
    return ScheduleEntry.query.filter_by(id=entry_id, user_id=g.current_user.id).first()


@schedule_bp.post("/<int:entry_id>/start")
@login_required
def start_session(entry_id):
    entry = _owned_entry(entry_id)
    if not entry:
        return jsonify({"error": "Scheduled session not found."}), 404
    if entry.status == "Completed":
        return jsonify({"error": "This study session is already completed."}), 400
    if entry.status == "InProgress":
        return jsonify({"error": "This study session is already in progress."}), 400
    entry.status = "InProgress"
    entry.started_at = utcnow()
    entry.ended_at = None
    entry.is_paused = False
    entry.paused_at = None
    entry.total_paused_seconds = 0
    db.session.add(SessionEvent(user_id=g.current_user.id, schedule_entry_id=entry.id, event_type="started", elapsed_seconds=0))
    db.session.commit()
    return jsonify({"message": "Study session started.", "entry": entry.as_dict()}), 200


@schedule_bp.post("/<int:entry_id>/pause")
@login_required
def pause_session(entry_id):
    entry = _owned_entry(entry_id)
    if not entry:
        return jsonify({"error": "Scheduled session not found."}), 404
    if entry.status != "InProgress" or entry.is_paused:
        return jsonify({"error": "Only a running study session can be paused."}), 400
    entry.is_paused = True
    entry.paused_at = utcnow()
    db.session.add(SessionEvent(user_id=g.current_user.id, schedule_entry_id=entry.id, event_type="paused"))
    db.session.commit()
    return jsonify({"message": "Study timer paused.", "entry": entry.as_dict()}), 200


@schedule_bp.post("/<int:entry_id>/resume")
@login_required
def resume_session(entry_id):
    entry = _owned_entry(entry_id)
    if not entry:
        return jsonify({"error": "Scheduled session not found."}), 404
    if not entry.is_paused or not entry.paused_at:
        return jsonify({"error": "This study session is not paused."}), 400
    entry.total_paused_seconds = (entry.total_paused_seconds or 0) + max(0, int((utcnow() - entry.paused_at).total_seconds()))
    entry.is_paused = False
    entry.paused_at = None
    db.session.add(SessionEvent(user_id=g.current_user.id, schedule_entry_id=entry.id, event_type="resumed", elapsed_seconds=entry.total_paused_seconds or 0))
    db.session.commit()
    return jsonify({"message": "Study timer resumed.", "entry": entry.as_dict()}), 200


@schedule_bp.post("/<int:entry_id>/extend")
@login_required
def extend_session(entry_id):
    entry = _owned_entry(entry_id)
    if not entry:
        return jsonify({"error": "Scheduled session not found."}), 404
    if entry.status != "InProgress":
        return jsonify({"error": "Only an in-progress session can be extended."}), 400
    data = request.get_json(silent=True) or {}
    try:
        minutes = int(data.get("minutes", 10))
    except (TypeError, ValueError):
        minutes = 10
    minutes = max(1, min(60, minutes))
    entry.duration_minutes += minutes
    entry.extended_minutes = (entry.extended_minutes or 0) + minutes
    db.session.add(SessionEvent(user_id=g.current_user.id, schedule_entry_id=entry.id, event_type="extended", payload={"minutes": minutes}))
    db.session.commit()
    return jsonify({"message": f"Session extended by {minutes} minutes.", "entry": entry.as_dict()}), 200


def _finish_entry(entry):
    now = utcnow()
    if entry.is_paused and entry.paused_at:
        entry.total_paused_seconds = (entry.total_paused_seconds or 0) + max(0, int((now - entry.paused_at).total_seconds()))
    if not entry.started_at:
        entry.started_at = now
    entry.status = "Completed"
    entry.ended_at = now
    entry.is_paused = False
    entry.paused_at = None
    elapsed = max(0, int((entry.ended_at - entry.started_at).total_seconds()))
    entry.actual_duration_seconds = max(0, elapsed - (entry.total_paused_seconds or 0))
    entry.topic.last_studied = now
    db.session.add(SessionEvent(user_id=g.current_user.id, schedule_entry_id=entry.id, event_type="completed", elapsed_seconds=entry.actual_duration_seconds, payload={"planned_minutes": entry.duration_minutes, "extended_minutes": entry.extended_minutes or 0}))
    db.session.commit()
    notify(g.current_user.id, f"Quiz unlocked for '{entry.topic.topic_name}'.", "quiz_unlock", email_event_key=f"quiz-unlocked-{entry.id}")
    send_event_email(g.current_user, "study_session_completed", "Study session completed", f"You completed your {entry.topic.topic_name} study session. Your quiz is now available.", category="quiz_reminder", event_key=f"study-session-completed-{entry.id}")
    return entry


@schedule_bp.post("/<int:entry_id>/end")
@login_required
def end_session(entry_id):
    entry = _owned_entry(entry_id)
    if not entry:
        return jsonify({"error": "Scheduled session not found."}), 404
    if entry.status != "InProgress":
        return jsonify({"error": "Only an in-progress study session can be ended."}), 400
    _finish_entry(entry)
    return jsonify({"message": "Study session completed. A quiz is now available.", "topic_id": entry.topic_id, "actual_duration_seconds": entry.actual_duration_seconds}), 200


@schedule_bp.post("/<int:entry_id>/complete")
@login_required
def complete_session(entry_id):
    """Backward-compatible alias for older frontend builds."""
    entry = _owned_entry(entry_id)
    if not entry:
        return jsonify({"error": "Scheduled session not found."}), 404
    if entry.status == "Completed":
        return jsonify({"error": "Study session is already completed."}), 400
    if entry.status == "Pending":
        entry.started_at = utcnow()
    _finish_entry(entry)
    return jsonify({"message": "Session marked complete. A quiz is now available.", "topic_id": entry.topic_id}), 200

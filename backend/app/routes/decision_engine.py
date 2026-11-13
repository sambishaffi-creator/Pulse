"""V13 decision-engine API: priorities, evidence and explainability."""
from flask import Blueprint, jsonify, g, request

from app.utils.validators import coerce_id
from app.extensions import db
from app.feature_models import EvidenceEvent, PriorityDecision
from app.models import Topic, Unit, Semester
from app.services.decision_engine import compute_topic_priority, latest_priorities, recompute_priorities
from app.utils.auth_utils import login_required
from app.utils.time_utils import utcnow


decision_bp = Blueprint("decision_engine", __name__, url_prefix="/api/decision-engine")


def _owned_topic(topic_id):
    return (Topic.query.join(Unit).join(Semester)
            .filter(Topic.id == topic_id, Semester.user_id == g.current_user.id).first())


@decision_bp.get("/priorities")
@login_required
def priorities():
    rows = recompute_priorities(g.current_user, persist=True)
    return jsonify({"engine_version": rows[0]["engine_version"] if rows else "v13.0", "priorities": rows})


@decision_bp.get("/priorities/<int:topic_id>")
@login_required
def topic_priority(topic_id):
    topic = _owned_topic(topic_id)
    if not topic:
        return jsonify({"error": "Topic not found."}), 404
    result = compute_topic_priority(g.current_user, topic, persist=True)
    db.session.commit()
    return jsonify(result)


@decision_bp.get("/priorities/<int:topic_id>/why")
@login_required
def why_topic(topic_id):
    topic = _owned_topic(topic_id)
    if not topic:
        return jsonify({"error": "Topic not found."}), 404
    result = compute_topic_priority(g.current_user, topic, persist=False)
    return jsonify({
        "topic_id": topic.id,
        "decision": result,
        "explanation": {
            "priority_is_not_mastery": True,
            "summary": f"{topic.topic_name} is {result['level']} priority because the engine combines mastery, exam timing, assessment trend, missed activity, misconceptions, decay, review due status and confidence calibration.",
            "components": result["evidence"]["components"],
            "reasons": result["reasons"],
        },
    })


@decision_bp.post("/evidence")
@login_required
def record_evidence():
    data = request.get_json(silent=True) or {}
    topic_id = coerce_id(data.get("topic_id"))
    topic = _owned_topic(topic_id) if topic_id else None
    if not topic:
        return jsonify({"error": "A valid owned topic_id is required."}), 400
    event_type = str(data.get("event_type") or "").strip()
    if not event_type or len(event_type) > 50:
        return jsonify({"error": "event_type is required and must be <= 50 characters."}), 400
    value = data.get("value")
    try:
        value = float(value) if value is not None else None
    except (TypeError, ValueError):
        return jsonify({"error": "value must be numeric when supplied."}), 400
    import json, math
    if value is not None and (not math.isfinite(value) or abs(value) > 1_000_000):
        return jsonify({"error": "value must be a finite number."}), 400
    confidence = data.get("confidence")
    if confidence is not None:
        try:
            confidence = float(confidence)
        except (TypeError, ValueError):
            return jsonify({"error": "confidence must be a number between 0 and 1."}), 400
        if not math.isfinite(confidence) or not 0 <= confidence <= 1:
            return jsonify({"error": "confidence must be a number between 0 and 1."}), 400
    source_id = data.get("source_id")
    if source_id is not None:
        try:
            source_id = int(source_id)
        except (TypeError, ValueError):
            return jsonify({"error": "source_id must be a whole number when supplied."}), 400
    payload = data.get("payload") if isinstance(data.get("payload"), dict) else {}
    if len(json.dumps(payload, default=str)) > 10_000:
        return jsonify({"error": "payload must be under 10 KB."}), 400
    # Client-reported evidence is always tagged as such; only server code
    # (e.g. quiz scoring) may write trusted source types.
    if EvidenceEvent.query.filter_by(user_id=g.current_user.id, topic_id=topic.id, source_type="student").count() >= 500:
        return jsonify({"error": "This topic already has the maximum number of self-reported evidence entries."}), 400
    event = EvidenceEvent(
        user_id=g.current_user.id, topic_id=topic.id, unit_id=topic.unit_id,
        event_type=event_type, source_type="student",
        source_id=source_id,
        value=value, confidence=confidence, payload=payload, occurred_at=utcnow(),
    )
    db.session.add(event)
    db.session.commit()
    return jsonify({"id": event.id, "message": "Evidence recorded.", "event_type": event.event_type}), 201


@decision_bp.get("/evidence/<int:topic_id>")
@login_required
def evidence(topic_id):
    topic = _owned_topic(topic_id)
    if not topic:
        return jsonify({"error": "Topic not found."}), 404
    events = (EvidenceEvent.query.filter_by(user_id=g.current_user.id, topic_id=topic.id)
              .order_by(EvidenceEvent.occurred_at.desc()).limit(100).all())
    return jsonify({"evidence": [{
        "id": e.id, "event_type": e.event_type, "source_type": e.source_type,
        "source_id": e.source_id, "value": e.value, "confidence": e.confidence,
        "payload": e.payload, "occurred_at": e.occurred_at.isoformat(),
    } for e in events]})


@decision_bp.get("/dashboard")
@login_required
def dashboard():
    rows = recompute_priorities(g.current_user, persist=True)
    return jsonify({
        "engine_version": "v13.0",
        "priority_levels": {level: sum(1 for r in rows if r["level"] == level) for level in ("URGENT", "HIGH", "MEDIUM", "LOW", "MAINTAIN", "DEFERRED")},
        "top_actions": rows[:10],
    })

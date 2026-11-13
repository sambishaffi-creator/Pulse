from flask import Blueprint, request, jsonify, g, current_app
from app.utils.validators import text_field
from app.extensions import db
from app.models import Unit, Semester, Topic
from app.utils.auth_utils import login_required

topics_bp = Blueprint("topics", __name__, url_prefix="/api")


def _get_owned_unit(unit_id):
    return (
        Unit.query.join(Semester)
        .filter(Unit.id == unit_id, Semester.user_id == g.current_user.id)
        .first()
    )


def _get_owned_topic(topic_id):
    return (
        Topic.query.join(Unit).join(Semester)
        .filter(Topic.id == topic_id, Semester.user_id == g.current_user.id)
        .first()
    )


@topics_bp.get("/units/<int:unit_id>/topics")
@login_required
def list_topics(unit_id):
    unit = _get_owned_unit(unit_id)
    if not unit:
        return jsonify({"error": "Unit not found."}), 404
    return jsonify({"topics": [t.as_dict() for t in unit.topics]}), 200


@topics_bp.post("/units/<int:unit_id>/topics")
@login_required
def create_topic(unit_id):
    unit = _get_owned_unit(unit_id)
    if not unit:
        return jsonify({"error": "Unit not found."}), 404

    data = request.get_json(silent=True) or {}
    name, name_err = text_field(data.get("topic_name"), 150)
    if name_err:
        return jsonify({"error": f"Topic name {name_err}."}), 400
    if not name:
        return jsonify({"error": "Topic name is required."}), 400
    max_topics = current_app.config.get("MAX_TOPICS_PER_UNIT", 100)
    if Topic.query.filter_by(unit_id=unit.id).count() >= max_topics:
        return jsonify({"error": f"A maximum of {max_topics} topics per unit is allowed."}), 400

    exists = Topic.query.filter_by(unit_id=unit.id, topic_name=name).first()
    if exists:
        return jsonify({"error": "A topic with this name already exists under this unit."}), 409

    topic = Topic(unit_id=unit.id, topic_name=name)
    db.session.add(topic)
    db.session.commit()
    return jsonify({"message": "Topic created.", "topic": topic.as_dict()}), 201


@topics_bp.put("/topics/<int:topic_id>")
@login_required
def rename_topic(topic_id):
    topic = _get_owned_topic(topic_id)
    if not topic:
        return jsonify({"error": "Topic not found."}), 404

    data = request.get_json(silent=True) or {}
    new_name, name_err = text_field(data.get("topic_name"), 150)
    if name_err:
        return jsonify({"error": f"Topic name {name_err}."}), 400
    if not new_name:
        return jsonify({"error": "Topic name is required."}), 400

    duplicate = Topic.query.filter(
        Topic.unit_id == topic.unit_id, Topic.topic_name == new_name, Topic.id != topic.id
    ).first()
    if duplicate:
        return jsonify({"error": "A topic with this name already exists under this unit."}), 409

    topic.topic_name = new_name
    db.session.commit()
    return jsonify({"message": "Topic renamed.", "topic": topic.as_dict()}), 200


@topics_bp.delete("/topics/<int:topic_id>")
@login_required
def delete_topic(topic_id):
    topic = _get_owned_topic(topic_id)
    if not topic:
        return jsonify({"error": "Topic not found."}), 404
    db.session.delete(topic)
    db.session.commit()
    return jsonify({"message": "Topic and all associated data deleted."}), 200

from app.utils.time_utils import local_today, local_now
from datetime import datetime, date
from flask import Blueprint, request, jsonify, g, current_app
from app.utils.validators import text_field
from app.extensions import db
from app.models import Semester, Unit
from app.utils.auth_utils import login_required

units_bp = Blueprint("units", __name__, url_prefix="/api")

VALID_DIFFICULTIES = {"Low", "Medium", "High"}


def _parse_date(value):
    return datetime.strptime(value, "%Y-%m-%d").date()


def _get_owned_semester(semester_id):
    return Semester.query.filter_by(id=semester_id, user_id=g.current_user.id).first()


@units_bp.get("/semesters/<int:semester_id>/units")
@login_required
def list_units(semester_id):
    semester = _get_owned_semester(semester_id)
    if not semester:
        return jsonify({"error": "Semester not found."}), 404
    return jsonify({"units": [u.as_dict() for u in semester.units]}), 200


@units_bp.post("/semesters/<int:semester_id>/units")
@login_required
def create_unit(semester_id):
    semester = _get_owned_semester(semester_id)
    if not semester:
        return jsonify({"error": "Semester not found."}), 404

    if len(semester.units) >= current_app.config["MAX_UNITS_PER_SEMESTER"]:
        return jsonify({"error": f"A maximum of {current_app.config['MAX_UNITS_PER_SEMESTER']} units per semester is allowed."}), 400

    data = request.get_json(silent=True) or {}
    name, name_err = text_field(data.get("unit_name"), 150)
    if name_err:
        return jsonify({"error": f"Unit name {name_err}."}), 400
    difficulty = data.get("difficulty_level", "Medium")

    try:
        exam_date = _parse_date(data.get("exam_date"))
    except (ValueError, TypeError):
        return jsonify({"error": "Please provide a valid examination date (YYYY-MM-DD)."}), 400

    if not name:
        return jsonify({"error": "Unit name is required."}), 400
    if difficulty not in VALID_DIFFICULTIES:
        return jsonify({"error": "Difficulty must be Low, Medium, or High."}), 400
    if exam_date < local_today() or exam_date < semester.start_date or exam_date > semester.end_date:
        return jsonify({"error": "Examination date must be in the future and within the semester's date range."}), 400

    unit = Unit(semester_id=semester.id, unit_name=name, exam_date=exam_date, difficulty_level=difficulty)
    db.session.add(unit)
    db.session.commit()
    return jsonify({"message": "Unit created.", "unit": unit.as_dict()}), 201


def _get_owned_unit(unit_id):
    return (
        Unit.query.join(Semester)
        .filter(Unit.id == unit_id, Semester.user_id == g.current_user.id)
        .first()
    )


@units_bp.put("/units/<int:unit_id>")
@login_required
def update_unit(unit_id):
    unit = _get_owned_unit(unit_id)
    if not unit:
        return jsonify({"error": "Unit not found."}), 404

    data = request.get_json(silent=True) or {}
    if "unit_name" in data and data["unit_name"].strip():
        unit.unit_name = data["unit_name"].strip()
    if "difficulty_level" in data:
        if data["difficulty_level"] not in VALID_DIFFICULTIES:
            return jsonify({"error": "Difficulty must be Low, Medium, or High."}), 400
        unit.difficulty_level = data["difficulty_level"]
    exam_changed = False
    if "exam_date" in data:
        try:
            new_date = _parse_date(data["exam_date"])
        except (ValueError, TypeError):
            return jsonify({"error": "Invalid exam date."}), 400
        exam_changed = new_date != unit.exam_date
        unit.exam_date = new_date

    db.session.commit()
    if exam_changed:        # the plan is built around exam dates: rebuild it only when the date really moved
        from app.services.session_reminders import replan_schedules
        replan_schedules({g.current_user.id})
    return jsonify({"message": "Unit updated.", "unit": unit.as_dict()}), 200


@units_bp.delete("/units/<int:unit_id>")
@login_required
def delete_unit(unit_id):
    unit = _get_owned_unit(unit_id)
    if not unit:
        return jsonify({"error": "Unit not found."}), 404
    db.session.delete(unit)
    db.session.commit()
    return jsonify({"message": "Unit and all associated data deleted."}), 200

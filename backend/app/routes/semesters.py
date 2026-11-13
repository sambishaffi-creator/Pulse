from app.utils.time_utils import local_today, local_now
from datetime import datetime, date
from flask import Blueprint, request, jsonify, g
from app.utils.validators import text_field
from app.extensions import db
from app.models import Semester
from app.services.notifications import notify
from app.services.email_service import send_event_email
from app.utils.auth_utils import login_required

semesters_bp = Blueprint("semesters", __name__, url_prefix="/api/semesters")


def _parse_date(value):
    return datetime.strptime(value, "%Y-%m-%d").date()


def _refresh_status(semester):
    if semester.end_date < local_today() and semester.status != "Closed":
        semester.status = "Closed"


@semesters_bp.get("")
@login_required
def list_semesters():
    semesters = Semester.query.filter_by(user_id=g.current_user.id).order_by(Semester.start_date.desc()).all()
    for s in semesters:
        _refresh_status(s)
    db.session.commit()
    return jsonify({"semesters": [s.to_dict() for s in semesters]}), 200


@semesters_bp.post("")
@login_required
def create_semester():
    data = request.get_json(silent=True) or {}
    name, name_err = text_field(data.get("semester_name"), 100)
    if name_err:
        return jsonify({"error": f"Semester name {name_err}."}), 400
    try:
        start = _parse_date(data.get("start_date"))
        end = _parse_date(data.get("end_date"))
    except (ValueError, TypeError):
        return jsonify({"error": "Please provide valid start and end dates (YYYY-MM-DD)."}), 400

    if not name:
        return jsonify({"error": "Semester name is required."}), 400
    if end <= start:
        return jsonify({"error": "End date must be after the start date."}), 400

    overlap = Semester.query.filter(
        Semester.user_id == g.current_user.id,
        Semester.status == "Active",
        Semester.start_date <= end,
        Semester.end_date >= start,
    ).first()

    if Semester.query.filter_by(user_id=g.current_user.id).count() >= 30:
        return jsonify({"error": "You can have at most 30 semesters. Delete old ones first."}), 400
    semester = Semester(user_id=g.current_user.id, semester_name=name, start_date=start, end_date=end)
    db.session.add(semester)
    db.session.commit()
    notify(g.current_user.id, f"Semester '{semester.semester_name}' has been created.", "account", email_event_key=f"semester-created-{semester.id}")

    response = {"message": "Semester created.", "semester": semester.to_dict()}
    if overlap:
        response["warning"] = f"This semester's dates overlap with '{overlap.semester_name}'."
    return jsonify(response), 201


@semesters_bp.put("/<int:semester_id>")
@login_required
def update_semester(semester_id):
    semester = Semester.query.filter_by(id=semester_id, user_id=g.current_user.id).first()
    if not semester:
        return jsonify({"error": "Semester not found."}), 404
    if semester.status == "Closed":
        return jsonify({"error": "Cannot edit a closed semester."}), 400

    data = request.get_json(silent=True) or {}
    try:
        if "start_date" in data:
            semester.start_date = _parse_date(data["start_date"])
        if "end_date" in data:
            semester.end_date = _parse_date(data["end_date"])
    except (ValueError, TypeError):
        return jsonify({"error": "Invalid date format."}), 400

    if "semester_name" in data:
        new_name, name_err = text_field(data["semester_name"], 100)
        if name_err:
            return jsonify({"error": f"Semester name {name_err}."}), 400
        if new_name:
            semester.semester_name = new_name

    if semester.end_date <= semester.start_date:
        return jsonify({"error": "End date must be after the start date."}), 400

    db.session.commit()
    send_event_email(g.current_user, "semester_updated", "Semester updated", f"Your semester '{semester.semester_name}' was updated successfully.", event_key=f"semester-updated-{semester.id}-{semester.end_date.isoformat()}-{semester.start_date.isoformat()}")
    return jsonify({"message": "Semester updated.", "semester": semester.to_dict()}), 200


@semesters_bp.delete("/<int:semester_id>")
@login_required
def delete_semester(semester_id):
    semester = Semester.query.filter_by(id=semester_id, user_id=g.current_user.id).first()
    if not semester:
        return jsonify({"error": "Semester not found."}), 404
    db.session.delete(semester)
    db.session.commit()
    return jsonify({"message": "Semester and all associated data deleted."}), 200

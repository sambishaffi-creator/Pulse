from datetime import datetime, time
from flask import Blueprint, request, jsonify, g
from app.extensions import db
from app.models import AvailabilityWindow, UnavailablePeriod
from app.utils.auth_utils import login_required

availability_bp = Blueprint("availability", __name__, url_prefix="/api/availability")

def _regenerate_after_change():
    try:
        from app.routes.schedule import regenerate_schedule_for_user
        regenerate_schedule_for_user(g.current_user)
    except Exception:
        # Availability itself must remain usable even if a student has not
        # created enough academic data for schedule generation yet.
        db.session.rollback()


def _parse_time(value):
    if not value:
        return None
    try:
        return datetime.strptime(value, "%H:%M").time()
    except (TypeError, ValueError):
        return None


def _parse_datetime(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
    except (TypeError, ValueError):
        return None


@availability_bp.get("/windows")
@login_required
def list_windows():
    rows = AvailabilityWindow.query.filter_by(user_id=g.current_user.id).order_by(AvailabilityWindow.day_of_week, AvailabilityWindow.start_time).all()
    return jsonify({"windows": [r.as_dict() for r in rows]}), 200


@availability_bp.post("/windows")
@login_required
def create_window():
    data = request.get_json(silent=True) or {}
    try:
        day = int(data.get("day_of_week"))
    except (TypeError, ValueError):
        return jsonify({"error": "day_of_week must be an integer from 0 (Monday) to 6 (Sunday)."}), 400
    if not 0 <= day <= 6:
        return jsonify({"error": "day_of_week must be between 0 and 6."}), 400
    start = _parse_time(data.get("start_time"))
    end = _parse_time(data.get("end_time"))
    bs = _parse_time(data.get("break_start_time")) if data.get("break_start_time") else None
    be = _parse_time(data.get("break_end_time")) if data.get("break_end_time") else None
    if not start or not end:
        return jsonify({"error": "Valid start_time and end_time are required in HH:MM format."}), 400
    if end <= start:
        return jsonify({"error": "end_time must be later than start_time."}), 400
    if (bs is None) != (be is None):
        return jsonify({"error": "Provide both break_start_time and break_end_time, or neither."}), 400
    if bs and not (start < bs < be < end):
        return jsonify({"error": "Break must fit strictly inside the availability window."}), 400
    if AvailabilityWindow.query.filter_by(user_id=g.current_user.id).count() >= 100:
        return jsonify({"error": "You can have at most 100 availability windows."}), 400
    row = AvailabilityWindow(user_id=g.current_user.id, day_of_week=day, start_time=start, end_time=end,
                             break_start_time=bs, break_end_time=be)
    db.session.add(row)
    db.session.commit()
    _regenerate_after_change()
    return jsonify({"window": row.as_dict()}), 201


@availability_bp.delete("/windows/<int:window_id>")
@login_required
def delete_window(window_id):
    row = AvailabilityWindow.query.filter_by(id=window_id, user_id=g.current_user.id).first()
    if not row:
        return jsonify({"error": "Availability window not found."}), 404
    db.session.delete(row)
    db.session.commit()
    _regenerate_after_change()
    return jsonify({"message": "Availability window deleted."}), 200


@availability_bp.get("/unavailable")
@login_required
def list_unavailable():
    rows = UnavailablePeriod.query.filter_by(user_id=g.current_user.id).order_by(UnavailablePeriod.start_datetime).all()
    return jsonify({"unavailable": [r.as_dict() for r in rows]}), 200


@availability_bp.post("/unavailable")
@login_required
def create_unavailable():
    data = request.get_json(silent=True) or {}
    start = _parse_datetime(data.get("start_datetime"))
    end = _parse_datetime(data.get("end_datetime"))
    if not start or not end:
        return jsonify({"error": "Valid start_datetime and end_datetime are required."}), 400
    if end <= start:
        return jsonify({"error": "end_datetime must be later than start_datetime."}), 400
    if UnavailablePeriod.query.filter_by(user_id=g.current_user.id).count() >= 200:
        return jsonify({"error": "You can have at most 200 unavailable periods. Delete past ones first."}), 400
    row = UnavailablePeriod(user_id=g.current_user.id, start_datetime=start, end_datetime=end,
                            reason=(data.get("reason") or "").strip()[:255] or None)
    db.session.add(row)
    db.session.commit()
    _regenerate_after_change()
    return jsonify({"unavailable": row.as_dict()}), 201


@availability_bp.delete("/unavailable/<int:period_id>")
@login_required
def delete_unavailable(period_id):
    row = UnavailablePeriod.query.filter_by(id=period_id, user_id=g.current_user.id).first()
    if not row:
        return jsonify({"error": "Unavailable period not found."}), 404
    db.session.delete(row)
    db.session.commit()
    _regenerate_after_change()
    return jsonify({"message": "Unavailable period deleted."}), 200

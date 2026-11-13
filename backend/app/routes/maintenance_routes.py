"""
Super Administrator maintenance-mode and feature kill-switch routes.
See app/services/maintenance.py for why this is a maintenance/read-only
switch rather than a literal database power switch, and for the file-based
storage that keeps it working independently of the database's own health.
"""
from flask import Blueprint, request, jsonify, g
from app.utils.auth_utils import superadmin_required
from app.services import maintenance as maintenance_service
from app.services.audit import log_action

maintenance_bp = Blueprint("maintenance", __name__, url_prefix="/api/superadmin/maintenance")


@maintenance_bp.get("")
@superadmin_required
def get_maintenance_state():
    return jsonify(maintenance_service.get_state()), 200


@maintenance_bp.post("/level")
@superadmin_required
def set_maintenance_level():
    data = request.get_json(silent=True) or {}
    level = data.get("level")
    message = data.get("message", "")
    if level not in ("off", "read_only", "full"):
        return jsonify({"error": "level must be one of: off, read_only, full."}), 400

    try:
        state = maintenance_service.set_level(level, message)
    except maintenance_service.MaintenanceStateError as exc:
        return jsonify({"error": str(exc)}), 500
    log_action(g.current_user, "set_maintenance_level", "system", None, f"level={level}")
    return jsonify({"message": f"Maintenance level set to '{level}'.", "state": state}), 200


@maintenance_bp.post("/feature")
@superadmin_required
def toggle_feature():
    data = request.get_json(silent=True) or {}
    feature_name = data.get("feature")
    enabled = bool(data.get("enabled", True))
    try:
        state = maintenance_service.set_feature(feature_name, enabled)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except maintenance_service.MaintenanceStateError as exc:
        return jsonify({"error": str(exc)}), 500

    log_action(g.current_user, "toggle_feature", "system", None, f"{feature_name}={enabled}")
    return jsonify({"message": f"'{feature_name}' is now {'enabled' if enabled else 'disabled'}.", "state": state}), 200

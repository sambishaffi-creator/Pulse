"""Super Administrator Configuration screen: which settings the app needs and whether they work.

GET  /api/superadmin/configuration                  instant report (no network calls, never returns secrets)
POST /api/superadmin/configuration/check/<service>  live test of one service (database, storage, email, ai, daraja, monitoring)
"""
from flask import Blueprint, g, jsonify, request, current_app

from app.extensions import limiter
from app.services import config_status
from app.services.audit import log_action
from app.utils.auth_utils import superadmin_required

configuration_bp = Blueprint("configuration", __name__, url_prefix="/api/superadmin/configuration")


def _no_store(response):
    response.headers["Cache-Control"] = "no-store"
    return response


@configuration_bp.get("")
@superadmin_required
def configuration_report():
    return _no_store(jsonify(config_status.build_report(current_app))), 200


@configuration_bp.post("/check/<service_id>")
@superadmin_required
@limiter.limit("30 per hour")
def configuration_check(service_id):
    if service_id not in config_status.CHECKABLE:
        return jsonify({"error": "Unknown service."}), 404
    payload = request.get_json(silent=True) or {}
    options = {}
    if service_id == "email" and payload.get("send_test"):
        options["send_test_to"] = g.current_user.email          # only ever to the Super Administrator's own address
    result = config_status.run_check(current_app, service_id, options)
    log_action(g.current_user, "config_check", "configuration", None, f"{service_id}: {result['status']}")
    return _no_store(jsonify({"service": service_id, **result})), 200

import io
import os
from app.services import media_service
from flask import Blueprint, request, jsonify, g, current_app, send_file
from app.utils.validators import coerce_id
from app.extensions import db, limiter
from app.models import Unit, Semester, ReportLog
from app.utils.auth_utils import login_required
from app.services.report_service import generate_csv, generate_pdf
from app.services.entitlements import has_active_access

reports_bp = Blueprint("reports", __name__, url_prefix="/api/reports")


@reports_bp.get("")
@login_required
def list_reports():
    logs = ReportLog.query.filter_by(user_id=g.current_user.id).order_by(ReportLog.generated_at.desc()).all()
    return jsonify({"reports": [r.as_dict() for r in logs]}), 200


@reports_bp.post("")
@login_required
@limiter.limit("10 per hour")
def create_report():
    if not has_active_access(g.current_user):
        return jsonify({"error": "This feature requires an active subscription.", "upgrade_required": True}), 402
    data = request.get_json(silent=True) or {}
    scope = data.get("scope", "semester")  # "unit" | "semester"
    fmt = data.get("format", "pdf")  # "pdf" | "csv"
    unit_id = coerce_id(data.get("unit_id"))
    semester_id = coerce_id(data.get("semester_id"))

    query = Unit.query.join(Semester).filter(Semester.user_id == g.current_user.id)
    if scope == "unit" and unit_id:
        query = query.filter(Unit.id == unit_id)
        title = "Unit Performance Report"
    elif semester_id:
        query = query.filter(Semester.id == semester_id)
        title = "Semester Performance Report"
    else:
        title = "Account Performance Report"
    units = query.all()

    output_folder = os.path.join(current_app.config["UPLOAD_FOLDER"], "reports")
    if fmt == "csv":
        path = generate_csv(units, output_folder, title=title.replace(" ", "_"))
        report_type = "csv"
    else:
        path = generate_pdf(units, output_folder, title=title, student_name=g.current_user.name)
        report_type = "pdf"

    log = ReportLog(user_id=g.current_user.id, report_type=report_type, file_path=media_service.store_report(path))
    db.session.add(log)
    db.session.commit()

    return jsonify({"message": "Report generated.", "report": log.as_dict(), "report_id": log.id}), 201


@reports_bp.get("/<int:report_id>/download")
@login_required
def download_report(report_id):
    log = ReportLog.query.filter_by(id=report_id, user_id=g.current_user.id).first()
    if log and media_service.is_stored_remotely(log.file_path):
        try:
            data = media_service.read_report_bytes(log.file_path)
        except Exception:  # noqa: BLE001 - storage outage or missing object
            current_app.logger.exception("Could not read report %s from object storage", report_id)
            return jsonify({"error": "Report file not found."}), 404
        ext = "pdf" if log.file_path.endswith(".pdf") else "csv"
        return send_file(io.BytesIO(data), as_attachment=True, download_name=f"studypulse-report-{log.id}.{ext}",
                         mimetype="application/pdf" if ext == "pdf" else "text/csv", max_age=0)
    if not log or not os.path.exists(log.file_path):
        return jsonify({"error": "Report file not found."}), 404
    reports_root = os.path.realpath(os.path.join(current_app.config["UPLOAD_FOLDER"], "reports"))
    report_path = os.path.realpath(log.file_path)
    if os.path.commonpath([reports_root, report_path]) != reports_root:
        current_app.logger.error("Blocked report path escape for report %s", report_id)
        return jsonify({"error": "Report file not found."}), 404
    return send_file(report_path, as_attachment=True, max_age=0, conditional=True)

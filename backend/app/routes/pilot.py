from datetime import date, datetime

from flask import Blueprint, Response, g, jsonify, request

from app.models import Semester, Unit
from app.services import pilot_service as ps
from app.utils.auth_utils import admin_required, login_required

pilot_bp = Blueprint("pilot", __name__, url_prefix="/api/pilot")


@pilot_bp.get("/status")
@login_required
def status():
    from app.feature_models import ExamResult, PilotParticipant
    row = PilotParticipant.query.filter_by(user_id=g.current_user.id).first()
    return jsonify({"participating": ps.is_participating(g.current_user.id), "cohort": row.cohort if row else None,
                    "consent_version": ps.CONSENT_VERSION, "consent_text": ps.CONSENT_TEXT,
                    "results_recorded": ExamResult.query.filter_by(user_id=g.current_user.id).count()})


@pilot_bp.put("/consent")
@login_required
def consent():
    data = request.get_json(silent=True) or {}
    if not isinstance(data.get("consent"), bool):
        return jsonify({"error": "consent must be true or false."}), 400
    row = ps.set_consent(g.current_user, data["consent"])      # a student cannot choose their cohort
    return jsonify({"participating": ps.is_participating(g.current_user.id), "cohort": row.cohort if row else None})


@pilot_bp.post("/exam-results")
@login_required
def add_exam_result():
    data = request.get_json(silent=True) or {}
    unit = (Unit.query.join(Semester, Semester.id == Unit.semester_id)
            .filter(Unit.id == data.get("unit_id"), Semester.user_id == g.current_user.id).first())
    if not unit:
        return jsonify({"error": "Unit not found."}), 404
    try:
        score = float(data.get("score_percent"))
    except (TypeError, ValueError):
        return jsonify({"error": "score_percent must be a number from 0 to 100."}), 400
    if not 0 <= score <= 100:
        return jsonify({"error": "score_percent must be from 0 to 100."}), 400
    sat_on = date.today()
    if data.get("sat_on"):
        try:
            sat_on = datetime.strptime(str(data["sat_on"]), "%Y-%m-%d").date()
        except ValueError:
            return jsonify({"error": "sat_on must look like 2026-11-30."}), 400
        if sat_on > date.today():
            return jsonify({"error": "The exam date cannot be in the future."}), 400
    row = ps.record_exam_result(g.current_user, unit, score, sat_on)
    return jsonify({"result": ps.result_dict(row)}), 201


@pilot_bp.get("/exam-results")
@login_required
def my_exam_results():
    """The student's own predicted-versus-actual record: how accurate was StudyPulse for them?"""
    from app.feature_models import ExamResult
    rows = ExamResult.query.filter_by(user_id=g.current_user.id).order_by(ExamResult.sat_on.desc()).all()
    return jsonify({"results": [ps.result_dict(r) for r in rows]})


@pilot_bp.get("/admin/summary")
@admin_required
def admin_summary():
    return jsonify(ps.summary(request.args.get("pass_mark", default=ps.PASS_MARK_DEFAULT, type=float)))


@pilot_bp.get("/admin/export.csv")
@admin_required
def admin_export():
    body = ps.export_csv(request.args.get("pass_mark", default=ps.PASS_MARK_DEFAULT, type=float))
    return Response(body, mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=studypulse-pilot-anonymised.csv"})


@pilot_bp.get("/calibration")
@login_required
def calibration():
    return jsonify(ps.calibration_status())


@pilot_bp.get("/admin/participants")
@admin_required
def admin_participants():
    return jsonify({"participants": ps.list_participants(), "cohorts": list(ps.COHORTS)})


@pilot_bp.put("/admin/participants/<int:user_id>/cohort")
@admin_required
def admin_set_cohort(user_id):
    cohort = (request.get_json(silent=True) or {}).get("cohort")
    row = ps.set_cohort(user_id, cohort)
    if not row:
        return jsonify({"error": "Participant not found, or cohort must be 'pilot' or 'control'."}), 400
    return jsonify({"user_id": user_id, "cohort": row.cohort})


@pilot_bp.get("/admin/comparison-scores")
@admin_required
def admin_comparison_scores():
    from app.feature_models import PilotComparisonScore
    rows = PilotComparisonScore.query.order_by(PilotComparisonScore.id).all()
    return jsonify({"count": len(rows), "scores": [{"id": r.id, "score_percent": r.score_percent, "pretest_percent": r.pretest_percent, "label": r.label} for r in rows]})


@pilot_bp.post("/admin/comparison-scores")
@admin_required
def admin_add_comparison_scores():
    data = request.get_json(silent=True) or {}
    rows, error = ps.parse_comparison_scores(data.get("scores"))
    if error:
        return jsonify({"error": error}), 400
    return jsonify({"added": ps.add_comparison_scores(rows, str(data.get("label") or "comparison"))}), 201


@pilot_bp.delete("/admin/comparison-scores")
@admin_required
def admin_clear_comparison_scores():
    return jsonify({"removed": ps.clear_comparison_scores()})


@pilot_bp.get("/survey")
@login_required
def get_survey():
    from app.feature_models import PilotSurvey
    row = PilotSurvey.query.filter_by(user_id=g.current_user.id).first()
    return jsonify({"items": list(ps.SURVEY_ITEMS), "survey": None if not row else
                    {**{k: getattr(row, k) for k in ps.SURVEY_ITEMS}, "comment": row.comment}})


@pilot_bp.put("/survey")
@login_required
def put_survey():
    if not ps.is_participating(g.current_user.id):
        return jsonify({"error": "Agree to take part in the pilot first."}), 403
    row, error = ps.save_survey(g.current_user.id, request.get_json(silent=True) or {})
    if error:
        return jsonify({"error": error}), 400
    return jsonify({"saved": True})

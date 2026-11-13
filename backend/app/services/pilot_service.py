"""Pilot tooling: capture real exam results, record consent, and produce an anonymised dataset plus the
statistics needed to answer 'does StudyPulse improve learning, and are its predictions right?'.

Honest limits are part of the output: with few students, or no control group, nothing here can prove
causation, and the summary says so.
"""
import csv
import hashlib
import hmac
import io
from datetime import date

from flask import current_app
from sqlalchemy import func

from app.extensions import db
from app.feature_models import ExamResult, PilotParticipant, ReadinessSnapshot
from app.models import QuizSession, ScheduleEntry, Topic, Unit, User
from app.services import learning_core as lc
from app.utils.time_utils import utcnow

CONSENT_VERSION = "pilot-2026-11"
PASS_MARK_DEFAULT = 50.0

CONSENT_TEXT = [
    "I agree to take part in a learning-impact pilot of StudyPulse.",
    "My quiz results, study activity and exam results may be used in an anonymised dataset. My name and email are never included.",
    "I can withdraw at any time; from then on my data is excluded from the dataset.",
    "Taking part does not affect my access, my grades or my subscription.",
]


def pseudonym(kind, value):
    key = str(current_app.config.get("SECRET_KEY", "")).encode()
    return hmac.new(key, f"{kind}:{value}".encode(), hashlib.sha256).hexdigest()[:12]


def set_consent(user, consent, cohort="pilot"):
    row = PilotParticipant.query.filter_by(user_id=user.id).first()
    if consent:
        if cohort not in ("pilot", "control"):
            cohort = "pilot"
        if not row:
            row = PilotParticipant(user_id=user.id, cohort=cohort, consent_version=CONSENT_VERSION)
            db.session.add(row)
        row.cohort, row.consent_version, row.consented_at, row.withdrawn_at = cohort, CONSENT_VERSION, utcnow(), None
    elif row:
        row.withdrawn_at = utcnow()
    db.session.commit()
    return row


def is_participating(user_id):
    row = PilotParticipant.query.filter_by(user_id=user_id).first()
    return bool(row and row.withdrawn_at is None)


def _freeze(user, unit):
    """StudyPulse's view of the student on exam day."""
    from app.services.risk_service import compute_unit_risk
    from app.services.v13_engine import compute_readiness, completion_counts, refresh_user_mastery
    refresh_user_mastery(user.id)
    snap = compute_readiness(user.id, unit.id)
    rng = (snap.evidence or {}).get("range") or {}
    topic_ids = [t.id for t in unit.topics]
    first = (ReadinessSnapshot.query.filter_by(user_id=user.id, unit_id=unit.id)
             .order_by(ReadinessSnapshot.calculated_at.asc()).first())
    minutes = 0
    if topic_ids:
        minutes = int(db.session.query(func.coalesce(func.sum(ScheduleEntry.duration_minutes), 0))
                      .filter(ScheduleEntry.user_id == user.id, ScheduleEntry.topic_id.in_(topic_ids),
                              ScheduleEntry.status == "Completed").scalar() or 0)
        quizzes = QuizSession.query.filter(QuizSession.user_id == user.id, QuizSession.topic_id.in_(topic_ids),
                                           QuizSession.score.isnot(None)).count()
    else:
        quizzes = 0
    done, missed = completion_counts(user.id)
    risk = compute_unit_risk(user, unit)
    return {"readiness_before": snap.readiness_score, "readiness_low": rng.get("low"), "readiness_high": rng.get("high"),
            "mean_mastery_before": risk["mastery"], "risk_level_before": risk["level"], "study_minutes": minutes,
            "quizzes_taken": quizzes, "completion_rate": round(done / (done + missed), 3) if (done + missed) else None,
            "readiness_first": first.readiness_score if first else None}


def record_exam_result(user, unit, score_percent, sat_on=None):
    sat_on = sat_on or date.today()
    row = ExamResult.query.filter_by(user_id=user.id, unit_id=unit.id).first()
    if not row:
        row = ExamResult(user_id=user.id, unit_id=unit.id, score_percent=score_percent, sat_on=sat_on)
        db.session.add(row)
    row.score_percent, row.sat_on, row.recorded_at = float(score_percent), sat_on, utcnow()
    for k, v in _freeze(user, unit).items():
        setattr(row, k, v)
    db.session.commit()
    return row


def result_dict(r):
    return {"id": r.id, "unit_id": r.unit_id, "score_percent": r.score_percent, "sat_on": r.sat_on.isoformat(),
            "predicted_readiness": r.readiness_before,
            "predicted_range": [r.readiness_low, r.readiness_high] if r.readiness_low is not None else None,
            "error": round(r.readiness_before - r.score_percent, 1) if r.readiness_before is not None else None,
            "inside_range": (r.readiness_low <= r.score_percent <= r.readiness_high) if r.readiness_low is not None else None,
            "risk_level_before": r.risk_level_before}


def _consented_rows():
    return (db.session.query(ExamResult, PilotParticipant)
            .join(PilotParticipant, PilotParticipant.user_id == ExamResult.user_id)
            .filter(PilotParticipant.withdrawn_at.is_(None)).all())


def export_rows(pass_mark=PASS_MARK_DEFAULT):
    rows = []
    for r, p in _consented_rows():
        rows.append({"student": pseudonym("student", r.user_id), "unit": pseudonym("unit", r.unit_id), "cohort": p.cohort,
                     "readiness_first": r.readiness_first, "readiness_before_exam": r.readiness_before,
                     "readiness_low": r.readiness_low, "readiness_high": r.readiness_high,
                     "mean_mastery_before": r.mean_mastery_before, "risk_level": r.risk_level_before,
                     "study_minutes": r.study_minutes, "quizzes_taken": r.quizzes_taken, "completion_rate": r.completion_rate,
                     "exam_percent": r.score_percent, "passed": int(r.score_percent >= pass_mark)})
    return rows


def export_csv(pass_mark=PASS_MARK_DEFAULT):
    rows = export_rows(pass_mark)
    out = io.StringIO()
    fields = list(rows[0].keys()) if rows else ["student", "unit", "cohort", "exam_percent"]
    w = csv.DictWriter(out, fieldnames=fields)
    w.writeheader()
    w.writerows(rows)
    return out.getvalue()


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 2) if xs else None


def summary(pass_mark=PASS_MARK_DEFAULT):
    pairs = _consented_rows()
    results = [r for r, _ in pairs]
    cohorts = {}
    for r, p in pairs:
        cohorts.setdefault(p.cohort, []).append(r)
    predicted = [(r.readiness_before, r.score_percent) for r in results if r.readiness_before is not None]
    errors = [a - b for a, b in predicted]
    in_range = [(r.readiness_low <= r.score_percent <= r.readiness_high) for r in results if r.readiness_low is not None]
    high = [r for r in results if r.risk_level_before == "high"]
    low = [r for r in results if r.risk_level_before == "low"]
    gains = [r.readiness_before - r.readiness_first for r in results
             if r.readiness_before is not None and r.readiness_first is not None]
    out = {
        "participants": PilotParticipant.query.filter(PilotParticipant.withdrawn_at.is_(None)).count(),
        "withdrawn": PilotParticipant.query.filter(PilotParticipant.withdrawn_at.isnot(None)).count(),
        "exam_results": len(results), "pass_mark": pass_mark,
        "prediction": {
            "correlation_readiness_vs_exam": (round(lc.pearson(*zip(*predicted)), 3) if len(predicted) >= 3 and lc.pearson(*zip(*predicted)) is not None else None),
            "mean_absolute_error": _mean([abs(e) for e in errors]),
            "bias_positive_means_overpredicts": _mean(errors),
            "range_coverage": round(sum(in_range) / len(in_range), 3) if in_range else None,
            "target_range_coverage": "about 0.95 if the band is well calibrated",
        },
        "risk_check": {
            "high_risk_students": len(high),
            "high_risk_who_scored_below_pass_mark": round(sum(r.score_percent < pass_mark for r in high) / len(high), 3) if high else None,
            "low_risk_students": len(low),
            "low_risk_who_passed": round(sum(r.score_percent >= pass_mark for r in low) / len(low), 3) if low else None,
        },
        "learning_gain": {"mean_readiness_change_first_to_exam": _mean(gains), "n": len(gains)},
        "by_cohort": {c: {"n": len(rs), "mean_exam_percent": _mean([r.score_percent for r in rs]),
                          "mean_study_minutes": _mean([r.study_minutes for r in rs])} for c, rs in cohorts.items()},
        "threshold_calibration": lc.calibrate_threshold([(r.mean_mastery_before, r.score_percent) for r in results], pass_mark=pass_mark),
        "current_threshold": lc.MASTERY_THRESHOLD_DEFAULT,
    }
    caveats = []
    if len(results) < 30:
        caveats.append(f"Only {len(results)} result(s): treat every figure as a pilot signal, not proof.")
    if "control" not in cohorts or "pilot" not in cohorts:
        caveats.append("There is no control cohort, so any improvement cannot be attributed to StudyPulse.")
    if out["threshold_calibration"] is None:
        caveats.append("Threshold calibration needs at least 10 results with both passes and fails.")
    caveats.append("Students choose whether to take part, which can bias who is in the sample.")
    out["caveats"] = caveats
    return out

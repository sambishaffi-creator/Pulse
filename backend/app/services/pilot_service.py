"""Pilot tooling: capture real exam results, record consent, and produce an anonymised dataset plus the
statistics needed to answer 'does StudyPulse improve learning, and are its predictions right?'.

Honest limits are part of the output: with few students, or no control group, nothing here can prove
causation, and the summary says so.
"""
import csv
import hashlib
import hmac
import io
from datetime import date, datetime, time, timedelta

from flask import current_app
from sqlalchemy import func

from app.extensions import db
from app.feature_models import ExamResult, PilotComparisonScore, PilotParticipant, PilotSurvey, ReadinessSnapshot
from app.models import QuizSession, ScheduleEntry, Topic, Unit, User
from app.services import learning_core as lc
from app.utils.time_utils import utcnow

CONSENT_VERSION = "pilot-2026-11"
COHORTS = ("pilot", "control")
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


def set_consent(user, consent, cohort=None):
    """Record consent. The COHORT (pilot or control) is set by the researcher, never by the student, so a
    student cannot choose which group they are in. A new participant defaults to "pilot"; an existing
    participant keeps the cohort they were given."""
    row = PilotParticipant.query.filter_by(user_id=user.id).first()
    if consent:
        if not row:
            row = PilotParticipant(user_id=user.id, cohort=cohort if cohort in COHORTS else "pilot", consent_version=CONSENT_VERSION)
            db.session.add(row)
        elif cohort in COHORTS:
            row.cohort = cohort
        row.consent_version, row.consented_at, row.withdrawn_at = CONSENT_VERSION, utcnow(), None
    elif row:
        row.withdrawn_at = utcnow()
    db.session.commit()
    return row


def set_cohort(user_id, cohort):
    row = PilotParticipant.query.filter_by(user_id=user_id).first()
    if not row or cohort not in COHORTS:
        return None
    row.cohort = cohort
    db.session.commit()
    return row


def list_participants():
    rows = (db.session.query(PilotParticipant, User).join(User, User.id == PilotParticipant.user_id)
            .order_by(PilotParticipant.consented_at.desc()).all())
    counts = dict(db.session.query(ExamResult.user_id, func.count(ExamResult.id)).group_by(ExamResult.user_id).all())
    return [{"user_id": u.id, "name": u.name, "email": u.email, "cohort": p.cohort, "withdrawn": p.withdrawn_at is not None,
             "consented_at": p.consented_at.isoformat() if p.consented_at else None, "exam_results": counts.get(u.id, 0)}
            for p, u in rows]


MAX_COMPARISON_ROWS = 500


def parse_comparison_scores(raw):
    """Accept a list of numbers, a list of {score_percent, pretest_percent}, or pasted text with one score per
    line ("62" or "62, 48" = exam, then pre-test).  Returns (rows, error)."""
    items = []
    if isinstance(raw, str):
        raw = [ln for ln in raw.replace(";", "\n").splitlines() if ln.strip()]
    if not isinstance(raw, list) or not raw:
        return None, "Give at least one score."
    for i, item in enumerate(raw, 1):
        try:
            if isinstance(item, dict):
                score, pre = item.get("score_percent"), item.get("pretest_percent")
            elif isinstance(item, str):
                parts = [x for x in item.replace("%", "").replace("\t", ",").split(",") if x.strip()]
                score, pre = parts[0], (parts[1] if len(parts) > 1 else None)
            else:
                score, pre = item, None
            score = float(score)
            pre = float(pre) if pre not in (None, "") else None
        except (TypeError, ValueError, IndexError):
            return None, f"Line {i} is not a number."
        if not 0 <= score <= 100 or (pre is not None and not 0 <= pre <= 100):
            return None, f"Line {i}: scores must be from 0 to 100."
        items.append((score, pre))
    if len(items) > MAX_COMPARISON_ROWS:
        return None, f"At most {MAX_COMPARISON_ROWS} scores at a time."
    return items, None


def add_comparison_scores(rows, label="comparison"):
    for score, pre in rows:
        db.session.add(PilotComparisonScore(label=(label or "comparison")[:40], score_percent=score, pretest_percent=pre))
    db.session.commit()
    return len(rows)


def clear_comparison_scores():
    n = PilotComparisonScore.query.delete()
    db.session.commit()
    return n


# ---------------------------------------------------------------- honesty labels shown next to every risk / readiness figure
CALIBRATION_MIN_RESULTS = 30
RISK_NOTE = "A weighted warning score from 0 to 100. It is not a probability that you will fail."
READINESS_NOTE = "A planning estimate of how prepared you are, shown as a range. It is not a prediction of your exam mark."


def calibration_status():
    """Has StudyPulse been compared with enough real exam results to say anything about its accuracy?"""
    n = len(_consented_rows())
    if n < CALIBRATION_MIN_RESULTS:
        return {"status": "insufficient_calibration_data", "n_results": n, "needed": CALIBRATION_MIN_RESULTS,
                "message": f"Not yet checked against real exam results ({n} of {CALIBRATION_MIN_RESULTS} needed). Treat these figures as guidance, not measurements."}
    return {"status": "compared_with_real_results", "n_results": n, "needed": CALIBRATION_MIN_RESULTS,
            "message": f"Compared with {n} real exam results in the pilot. Accuracy is reported in the pilot summary."}


def is_participating(user_id):
    row = PilotParticipant.query.filter_by(user_id=user_id).first()
    return bool(row and row.withdrawn_at is None)


SNAPSHOT_MAX_AGE_DAYS = 120


def prediction_for(user_id, unit_id, taken_on):
    """The readiness StudyPulse had recorded BEFORE the exam: the latest snapshot on or before the exam day, not
    older than SNAPSHOT_MAX_AGE_DAYS. Using a snapshot taken before the exam keeps the prediction honest; a
    figure computed after the exam (when the student types the result in) could be contaminated by hindsight."""
    end = datetime.combine(taken_on, time.max)
    return (ReadinessSnapshot.query.filter(ReadinessSnapshot.user_id == user_id, ReadinessSnapshot.unit_id == unit_id,
                                           ReadinessSnapshot.calculated_at <= end,
                                           ReadinessSnapshot.calculated_at >= end - timedelta(days=SNAPSHOT_MAX_AGE_DAYS))
            .order_by(ReadinessSnapshot.calculated_at.desc()).first())


def snapshot_job(today=None):
    """Scheduled job: for consenting students, record a readiness snapshot for every unit whose exam is within 60
    days and that has none in the last 2 days, so that a prediction exists BEFORE the exam happens."""
    from app.models import Semester
    from app.services.v13_engine import compute_readiness, refresh_user_mastery
    from app.utils.time_utils import local_today
    today = today or local_today()
    made = 0
    for p in PilotParticipant.query.filter(PilotParticipant.withdrawn_at.is_(None)).all():
        units = (Unit.query.join(Semester, Semester.id == Unit.semester_id)
                 .filter(Semester.user_id == p.user_id, Unit.exam_date >= today, Unit.exam_date <= today + timedelta(days=60)).all())
        if not units:
            continue
        refresh_user_mastery(p.user_id)
        for u in units:
            recent = ReadinessSnapshot.query.filter(ReadinessSnapshot.user_id == p.user_id, ReadinessSnapshot.unit_id == u.id,
                                                    ReadinessSnapshot.calculated_at >= utcnow() - timedelta(days=2)).first()
            if not recent:
                snap = compute_readiness(p.user_id, u.id, commit=True)
                made += 1 if snap is not None else 0
    return {"snapshots": made}


def _freeze(user, unit, sat_on=None):
    """StudyPulse's view of the student on exam day, preferring a snapshot recorded before the exam."""
    from app.services.risk_service import compute_unit_risk
    from app.services.v13_engine import compute_readiness, completion_counts, refresh_user_mastery
    refresh_user_mastery(user.id)
    before = prediction_for(user.id, unit.id, sat_on) if sat_on else None
    snap = before or compute_readiness(user.id, unit.id)
    source = "snapshot_before_exam" if before else "computed_when_recorded"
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
            "readiness_first": first.readiness_score if first else None, "prediction_source": source}


def record_exam_result(user, unit, score_percent, sat_on=None):
    sat_on = sat_on or date.today()
    row = ExamResult.query.filter_by(user_id=user.id, unit_id=unit.id).first()
    if not row:
        row = ExamResult(user_id=user.id, unit_id=unit.id, score_percent=score_percent, sat_on=sat_on)
        db.session.add(row)
    row.score_percent, row.sat_on, row.recorded_at = float(score_percent), sat_on, utcnow()
    for k, v in _freeze(user, unit, sat_on).items():
        setattr(row, k, v)
    db.session.commit()
    return row


def result_dict(r):
    return {"id": r.id, "unit_id": r.unit_id, "score_percent": r.score_percent, "sat_on": r.sat_on.isoformat(),
            "predicted_readiness": r.readiness_before,
            "predicted_range": [r.readiness_low, r.readiness_high] if r.readiness_low is not None else None,
            "error": round(r.readiness_before - r.score_percent, 1) if r.readiness_before is not None else None,
            "inside_range": (r.readiness_low <= r.score_percent <= r.readiness_high) if r.readiness_low is not None else None,
            "risk_level_before": r.risk_level_before, "prediction_source": r.prediction_source}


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
    # Group comparison: app users (pilot cohort) against everyone in the comparison group (control cohort that
    # recorded results in the app, plus anonymous scores an admin entered).
    app_scores = [r.score_percent for r, p in pairs if p.cohort == "pilot"]
    external = PilotComparisonScore.query.all()
    comp_scores = [r.score_percent for r, p in pairs if p.cohort == "control"] + [e.score_percent for e in external]
    comparison = lc.welch_compare(app_scores, comp_scores)
    out["comparison"] = {"app_group_n": len(app_scores), "comparison_group_n": len(comp_scores), "external_scores": len(external),
                         "result": comparison, "adjusted_for_pretest": False}
    snap_based = sum(1 for r in results if r.prediction_source == "snapshot_before_exam")
    out["prediction"]["snapshot_before_exam"] = snap_based
    out["prediction"]["computed_after_exam"] = len(results) - snap_based
    out["survey"] = survey_summary()
    caveats = []
    if len(results) - snap_based > 0:
        caveats.append(f"{len(results) - snap_based} of {len(results)} prediction(s) were computed when the result was entered, not before the exam, so they may be flattered by hindsight.")
    if comparison is None:
        caveats.append("Group comparison needs at least 2 scores in each group.")
    else:
        caveats.append("The group difference is NOT adjusted for pre-test scores; adjust in a spreadsheet if the groups started differently.")
    if len(results) < 30:
        caveats.append(f"Only {len(results)} result(s): treat every figure as a pilot signal, not proof.")
    if "control" not in cohorts and not external:
        caveats.append("There is no comparison group, so any improvement cannot be attributed to StudyPulse.")
    if out["threshold_calibration"] is None:
        caveats.append("Threshold calibration needs at least 10 results with both passes and fails.")
    caveats.append("Students choose whether to take part, which can bias who is in the sample.")
    out["caveats"] = caveats
    return out


# ---------------------------------------------------------------- survey
SURVEY_ITEMS = ("useful", "clear_plan", "trust_predictions", "easy_to_use", "would_recommend")


def save_survey(user_id, data):
    """Validate five 1-to-5 ratings (and an optional comment). Returns (row, error)."""
    ratings = {}
    for k in SURVEY_ITEMS:
        v = data.get(k)
        if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= 5:
            return None, f"{k} must be a whole number from 1 to 5."
        ratings[k] = v
    comment = str(data.get("comment") or "").strip()[:500] or None
    row = PilotSurvey.query.filter_by(user_id=user_id).first() or PilotSurvey(user_id=user_id)
    for k, v in ratings.items():
        setattr(row, k, v)
    row.comment, row.updated_at = comment, utcnow()
    db.session.add(row)
    db.session.commit()
    return row, None


def survey_summary():
    rows = (db.session.query(PilotSurvey).join(PilotParticipant, PilotParticipant.user_id == PilotSurvey.user_id)
            .filter(PilotParticipant.withdrawn_at.is_(None)).all())
    return {"n": len(rows), "means": {k: _mean([getattr(r, k) for r in rows]) for k in SURVEY_ITEMS} if rows else None}

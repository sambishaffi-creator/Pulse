"""Pilot rigour: predictions come from BEFORE the exam; a cron job records them; five-question survey."""
import datetime as dt
from datetime import timedelta

import pytest

from app.extensions import db
from app.feature_models import ExamResult, PilotParticipant, PilotSurvey, ReadinessSnapshot
from app.models import QuizSession
from app.services import pilot_service as ps
from app.utils.time_utils import local_today, utcnow
from tests.conftest import auth_headers, make_user
from tests.test_intelligence import build_academic


def snap(user, unit, score, days_ago, low=None, high=None):
    s = ReadinessSnapshot(user_id=user.id, unit_id=unit.id, readiness_score=score, confidence=0.5, calculated_at=utcnow() - timedelta(days=days_ago),
                          evidence={"range": {"low": low if low is not None else score - 10, "high": high if high is not None else score + 10}}, gaps=[], limitations=[])
    db.session.add(s); db.session.commit()
    return s


def test_prediction_for_picks_the_latest_snapshot_on_or_before_the_exam(app, db, student_user):
    unit, _ = build_academic(db, student_user)
    snap(student_user, unit, 40, 20); snap(student_user, unit, 55, 6); late = snap(student_user, unit, 90, 0)   # taken after the exam
    exam_day = local_today() - timedelta(days=2)
    got = ps.prediction_for(student_user.id, unit.id, exam_day)
    assert got.readiness_score == 55 and got.id != late.id


def test_snapshots_older_than_120_days_are_not_used(app, db, student_user):
    unit, _ = build_academic(db, student_user)
    snap(student_user, unit, 33, 200)
    assert ps.prediction_for(student_user.id, unit.id, local_today()) is None


def test_the_recorded_prediction_is_the_pre_exam_snapshot_and_cannot_be_changed_by_later_study(client, app, db, student_user):
    unit, (t,) = build_academic(db, student_user, mastery=0, exam_in_days=3)
    snap(student_user, unit, 48, 5, low=38, high=60)
    r = client.post("/api/pilot/exam-results", json={"unit_id": unit.id, "score_percent": 71, "sat_on": (local_today() - timedelta(days=1)).isoformat()},
                    headers=auth_headers(student_user))
    assert r.status_code == 201
    body = r.get_json()["result"]
    assert body["predicted_readiness"] == 48 and body["predicted_range"] == [38, 60] and body["prediction_source"] == "snapshot_before_exam"
    assert ExamResult.query.one().prediction_source == "snapshot_before_exam"


def test_without_a_pre_exam_snapshot_the_result_says_the_prediction_was_computed_after(client, app, db, student_user):
    unit, (t,) = build_academic(db, student_user, mastery=0, exam_in_days=3)
    db.session.add(QuizSession(topic_id=t.id, user_id=student_user.id, score=60, question_ids=[])); db.session.commit()
    body = client.post("/api/pilot/exam-results", json={"unit_id": unit.id, "score_percent": 50}, headers=auth_headers(student_user)).get_json()["result"]
    assert body["prediction_source"] == "computed_when_recorded" and body["predicted_readiness"] is not None


def test_snapshot_job_records_predictions_only_for_consenting_students_with_an_exam_soon(app, db, student_user):
    other = make_user(db, email="nj@t.io")
    soon, _ = build_academic(db, student_user, unit_name="Soon", exam_in_days=20)
    far, _ = build_academic(db, student_user, unit_name="Far", exam_in_days=150)
    theirs, _ = build_academic(db, other, unit_name="NotConsenting", exam_in_days=10)
    db.session.add(PilotParticipant(user_id=student_user.id, cohort="pilot", consent_version="v")); db.session.commit()
    out = ps.snapshot_job()
    assert out["snapshots"] == 1
    assert ReadinessSnapshot.query.filter_by(unit_id=soon.id).count() == 1
    assert ReadinessSnapshot.query.filter_by(unit_id=far.id).count() == 0 and ReadinessSnapshot.query.filter_by(unit_id=theirs.id).count() == 0
    assert ps.snapshot_job()["snapshots"] == 0                                  # one every two days at most, not one per run


def test_withdrawn_students_get_no_snapshots(app, db, student_user):
    build_academic(db, student_user, exam_in_days=10)
    db.session.add(PilotParticipant(user_id=student_user.id, cohort="pilot", consent_version="v", withdrawn_at=utcnow())); db.session.commit()
    assert ps.snapshot_job()["snapshots"] == 0


def test_the_job_is_registered_with_the_scheduler(app):
    import inspect
    from app.routes import internal
    assert "pilot_readiness_snapshots" in inspect.getsource(internal.run_scheduled_jobs)


def test_summary_counts_and_warns_about_hindsight_predictions(client, db, admin_user):
    from tests.test_pilot import _participant
    _participant(db, 1, exam=70)                       # inserted with no prediction_source: computed after
    u = _participant(db, 2, exam=60)
    ExamResult.query.filter_by(user_id=u.id).update({"prediction_source": "snapshot_before_exam"}); db.session.commit()
    s = client.get("/api/pilot/admin/summary", headers=auth_headers(admin_user)).get_json()
    assert s["prediction"]["snapshot_before_exam"] == 1 and s["prediction"]["computed_after_exam"] == 1
    assert any("hindsight" in c for c in s["caveats"])


# ---------------------------------------------------------------- survey
GOOD = {"useful": 4, "clear_plan": 5, "trust_predictions": 3, "easy_to_use": 4, "would_recommend": 5, "comment": "Helpful."}


def test_only_participants_can_answer_and_answers_are_validated(client, db, student_user):
    h = auth_headers(student_user)
    assert client.put("/api/pilot/survey", json=GOOD, headers=h).status_code == 403
    client.put("/api/pilot/consent", json={"consent": True}, headers=h)
    for bad in ({**GOOD, "useful": 0}, {**GOOD, "useful": 6}, {**GOOD, "useful": "4"}, {**GOOD, "useful": True}, {k: v for k, v in GOOD.items() if k != "easy_to_use"}):
        assert client.put("/api/pilot/survey", json=bad, headers=h).status_code == 400, bad
    assert client.put("/api/pilot/survey", json=GOOD, headers=h).status_code == 200
    got = client.get("/api/pilot/survey", headers=h).get_json()
    assert got["survey"]["clear_plan"] == 5 and got["survey"]["comment"] == "Helpful." and len(got["items"]) == 5


def test_resubmitting_updates_the_single_answer_and_long_comments_are_cut(client, db, student_user):
    h = auth_headers(student_user)
    client.put("/api/pilot/consent", json={"consent": True}, headers=h)
    client.put("/api/pilot/survey", json=GOOD, headers=h)
    client.put("/api/pilot/survey", json={**GOOD, "useful": 1, "comment": "x" * 900}, headers=h)
    row = PilotSurvey.query.one()
    assert row.useful == 1 and len(row.comment) == 500


def test_survey_averages_reach_the_summary_and_exclude_withdrawn_students(client, db, student_user, admin_user):
    other = make_user(db, email="sv2@t.io")
    for u, useful in ((student_user, 5), (other, 3)):
        h = auth_headers(u)
        client.put("/api/pilot/consent", json={"consent": True}, headers=h)
        client.put("/api/pilot/survey", json={**GOOD, "useful": useful}, headers=h)
    s = client.get("/api/pilot/admin/summary", headers=auth_headers(admin_user)).get_json()["survey"]
    assert s["n"] == 2 and s["means"]["useful"] == 4.0
    client.put("/api/pilot/consent", json={"consent": False}, headers=auth_headers(other))
    s = client.get("/api/pilot/admin/summary", headers=auth_headers(admin_user)).get_json()["survey"]
    assert s["n"] == 1 and s["means"]["useful"] == 5.0

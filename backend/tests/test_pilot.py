"""Item 9: pilot tooling - consent, real exam results, anonymised export, honest statistics."""
import datetime as dt
from datetime import timedelta

import pytest

from app.extensions import db
from app.feature_models import ExamResult, PilotParticipant
from app.models import QuizSession, ScheduleEntry
from app.services import pilot_service as ps
from app.utils.time_utils import local_today, utcnow
from tests.conftest import auth_headers, make_user
from tests.test_intelligence import build_academic


def test_consent_can_be_given_and_withdrawn(client, db, student_user):
    h = auth_headers(student_user)
    assert client.get("/api/pilot/status", headers=h).get_json()["participating"] is False
    assert client.put("/api/pilot/consent", json={"consent": "yes"}, headers=h).status_code == 400
    # a student cannot pick their own cohort; asking for "control" is ignored
    assert client.put("/api/pilot/consent", json={"consent": True, "cohort": "control"}, headers=h).get_json() == {"participating": True, "cohort": "pilot"}
    assert client.put("/api/pilot/consent", json={"consent": False}, headers=h).get_json()["participating"] is False
    assert len(client.get("/api/pilot/status", headers=h).get_json()["consent_text"]) >= 3


def test_recording_an_exam_result_freezes_what_studypulse_predicted(client, db, student_user):
    unit, (t,) = build_academic(db, student_user, mastery=0, exam_in_days=5)
    db.session.add(QuizSession(topic_id=t.id, user_id=student_user.id, score=60, question_ids=[], session_date=utcnow() - timedelta(days=2)))
    db.session.add(ScheduleEntry(user_id=student_user.id, topic_id=t.id, scheduled_date=local_today() - timedelta(days=3), duration_minutes=90, status="Completed"))
    db.session.commit()
    h = auth_headers(student_user)
    r = client.post("/api/pilot/exam-results", json={"unit_id": unit.id, "score_percent": 72}, headers=h)
    assert r.status_code == 201
    body = r.get_json()["result"]
    assert body["predicted_readiness"] is not None and body["predicted_range"][0] <= body["predicted_range"][1]
    row = ExamResult.query.one()
    assert row.study_minutes == 90 and row.quizzes_taken == 1 and row.risk_level_before in ("low", "moderate", "high")
    # a later change to the student's data must not rewrite history
    frozen = row.readiness_before
    db.session.add(QuizSession(topic_id=t.id, user_id=student_user.id, score=5, question_ids=[]))
    db.session.commit()
    assert db.session.get(ExamResult, row.id).readiness_before == frozen
    mine = client.get("/api/pilot/exam-results", headers=h).get_json()["results"]
    assert len(mine) == 1 and mine[0]["error"] == pytest.approx(frozen - 72, abs=0.1)


def test_exam_result_validation_and_ownership(client, db, student_user):
    unit, _ = build_academic(db, student_user)
    h = auth_headers(student_user)
    post = lambda **kw: client.post("/api/pilot/exam-results", json=kw, headers=h)
    assert post(unit_id=unit.id, score_percent=120).status_code == 400
    assert post(unit_id=unit.id, score_percent="abc").status_code == 400
    assert post(unit_id=unit.id, score_percent=50, sat_on=(dt.date.today() + timedelta(days=3)).isoformat()).status_code == 400
    assert post(unit_id=unit.id, score_percent=50, sat_on="not-a-date").status_code == 400
    other = make_user(db, email="o2@t.io")
    assert client.post("/api/pilot/exam-results", json={"unit_id": unit.id, "score_percent": 50}, headers=auth_headers(other)).status_code == 404
    assert post(unit_id=unit.id, score_percent=55).status_code == 201
    assert post(unit_id=unit.id, score_percent=61).status_code == 201          # re-entering updates, never duplicates
    assert ExamResult.query.count() == 1 and ExamResult.query.one().score_percent == 61


def test_admin_endpoints_are_admin_only(client, db, student_user, admin_user):
    for url in ("/api/pilot/admin/summary", "/api/pilot/admin/export.csv"):
        assert client.get(url, headers=auth_headers(student_user)).status_code in (401, 403)
        assert client.get(url, headers=auth_headers(admin_user)).status_code == 200


def _participant(db, i, exam, cohort="pilot", consented=True, readiness=None, mastery=None, risk="low", first=None):
    u = make_user(db, email=f"p{i}@t.io")
    unit, _ = build_academic(db, u, unit_name=f"U{i}")
    if consented:
        db.session.add(PilotParticipant(user_id=u.id, cohort=cohort, consent_version="v"))
    r = readiness if readiness is not None else exam
    db.session.add(ExamResult(user_id=u.id, unit_id=unit.id, score_percent=exam, sat_on=dt.date.today(), readiness_before=r,
                              readiness_low=r - 15, readiness_high=r + 15, mean_mastery_before=mastery if mastery is not None else r,
                              risk_level_before=risk, study_minutes=300, quizzes_taken=4, readiness_first=first))
    db.session.commit()
    return u


def test_export_is_anonymised_and_only_includes_consenting_students(client, db, admin_user):
    a = _participant(db, 1, 70)
    _participant(db, 2, 40, consented=False)                              # never consented
    w = _participant(db, 3, 55)
    ps.set_consent(w, False)                                                # withdrew
    csv_text = client.get("/api/pilot/admin/export.csv", headers=auth_headers(admin_user)).get_data(as_text=True)
    lines = csv_text.strip().splitlines()
    assert len(lines) == 2                                                  # header + the one consenting student
    for secret in (a.email, a.name, "p1@t.io", "U1"):
        assert secret not in csv_text
    assert "student" in lines[0] and "exam_percent" in lines[0] and ps.pseudonym("student", a.id) in lines[1]


def test_pseudonyms_are_stable_per_student_and_different_between_students(app):
    assert ps.pseudonym("student", 1) == ps.pseudonym("student", 1) != ps.pseudonym("student", 2)
    assert ps.pseudonym("student", 1) != ps.pseudonym("unit", 1)


def test_summary_statistics_and_honest_caveats(client, db, admin_user):
    # predictions track the exam well; mastery >= 62 passes, below fails
    for i, m in enumerate(range(30, 94, 5)):
        _participant(db, i, exam=70 if m >= 62 else 35, readiness=m, mastery=m, risk="low" if m >= 62 else "high",
                     cohort="pilot" if i % 2 else "control", first=m - 10)
    s = client.get("/api/pilot/admin/summary", headers=auth_headers(admin_user)).get_json()
    assert s["exam_results"] == 13 and s["participants"] == 13
    assert s["prediction"]["correlation_readiness_vs_exam"] > 0.8
    assert s["risk_check"]["high_risk_who_scored_below_pass_mark"] == 1.0 and s["risk_check"]["low_risk_who_passed"] == 1.0
    assert 60 <= s["threshold_calibration"]["threshold"] <= 64
    assert s["learning_gain"]["mean_readiness_change_first_to_exam"] == pytest.approx(10)
    assert set(s["by_cohort"]) == {"pilot", "control"}
    assert any("Only 13 result" in c for c in s["caveats"]) and not any("no comparison group" in c.lower() for c in s["caveats"])


def test_summary_says_when_there_is_no_control_group_and_handles_empty(client, db, admin_user):
    s = client.get("/api/pilot/admin/summary", headers=auth_headers(admin_user)).get_json()
    assert s["exam_results"] == 0 and s["prediction"]["correlation_readiness_vs_exam"] is None
    assert any("no comparison group" in c.lower() for c in s["caveats"]) and s["threshold_calibration"] is None

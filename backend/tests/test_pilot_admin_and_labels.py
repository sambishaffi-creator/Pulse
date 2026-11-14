"""Pilot admin screen (cohorts, comparison scores, group comparison), honesty labels, question screen endpoints."""
import statistics

import pytest

from app.extensions import db
from app.feature_models import PilotComparisonScore, PilotParticipant
from app.models import Question
from app.services import learning_core as lc, pilot_service as ps
from tests.conftest import auth_headers, make_user
from tests.test_intelligence import build_academic
from tests.test_pilot import _participant


# ---------------------------------------------------------------- statistics
def test_t_quantiles_match_the_standard_table():
    assert lc.t_ppf(0.975, 10) == pytest.approx(2.2281, abs=1e-3)
    assert lc.t_ppf(0.975, 30) == pytest.approx(2.0423, abs=1e-3)
    assert lc.t_ppf(0.975, 2) == pytest.approx(4.3027, abs=1e-3)
    assert lc.t_cdf(0, 7) == pytest.approx(0.5)


def test_welch_compare_known_example_and_small_groups_get_wider_intervals():
    r = lc.welch_compare([70, 75, 80, 65, 72, 78], [60, 62, 70, 58, 65, 64])
    assert r["difference"] == pytest.approx(10.17, abs=0.01) and r["ci_excludes_zero"] and r["ci_low"] == pytest.approx(3.8, abs=0.05)
    assert r["df"] == pytest.approx(9.4, abs=0.1)
    big = lc.welch_compare([70, 75, 80, 65, 72, 78] * 5, [60, 62, 70, 58, 65, 64] * 5)
    assert (big["ci_high"] - big["ci_low"]) < (r["ci_high"] - r["ci_low"])


def test_welch_compare_refuses_what_it_cannot_judge():
    assert lc.welch_compare([70], [60, 61]) is None and lc.welch_compare([50, 50], [50, 50]) is None
    assert lc.welch_compare([1, 2, None], [3, 4])["n_a"] == 2


def test_no_difference_has_an_interval_that_includes_zero():
    r = lc.welch_compare([60, 70, 80, 65], [62, 71, 79, 66])
    assert not r["ci_excludes_zero"] and r["ci_low"] < 0 < r["ci_high"]


# ---------------------------------------------------------------- cohorts
def test_a_student_cannot_choose_their_cohort_but_an_admin_can_assign_one(client, db, student_user, admin_user):
    h = auth_headers(student_user)
    client.put("/api/pilot/consent", json={"consent": True, "cohort": "control"}, headers=h)
    assert PilotParticipant.query.one().cohort == "pilot"
    ah = auth_headers(admin_user)
    listing = client.get("/api/pilot/admin/participants", headers=ah).get_json()
    assert listing["participants"][0]["email"] == student_user.email and listing["cohorts"] == ["pilot", "control"]
    assert client.put(f"/api/pilot/admin/participants/{student_user.id}/cohort", json={"cohort": "control"}, headers=ah).status_code == 200
    assert PilotParticipant.query.one().cohort == "control"
    # re-consenting keeps the researcher's assignment
    client.put("/api/pilot/consent", json={"consent": False}, headers=h)
    client.put("/api/pilot/consent", json={"consent": True}, headers=h)
    assert PilotParticipant.query.one().cohort == "control"
    assert client.put(f"/api/pilot/admin/participants/{student_user.id}/cohort", json={"cohort": "vip"}, headers=ah).status_code == 400
    assert client.put("/api/pilot/admin/participants/9999/cohort", json={"cohort": "pilot"}, headers=ah).status_code == 400


def test_cohort_endpoints_are_admin_only(client, db, student_user):
    h = auth_headers(student_user)
    for method, url in (("get", "/api/pilot/admin/participants"), ("get", "/api/pilot/admin/comparison-scores")):
        assert getattr(client, method)(url, headers=h).status_code in (401, 403)
    assert client.put(f"/api/pilot/admin/participants/{student_user.id}/cohort", json={"cohort": "control"}, headers=h).status_code in (401, 403)
    assert client.post("/api/pilot/admin/comparison-scores", json={"scores": [50]}, headers=h).status_code in (401, 403)


# ---------------------------------------------------------------- comparison scores
def test_parse_comparison_scores_accepts_pasted_text_numbers_and_objects():
    rows, err = ps.parse_comparison_scores("62\n48, 40\n 71 %\n\n55;66")
    assert err is None and rows == [(62.0, None), (48.0, 40.0), (71.0, None), (55.0, None), (66.0, None)]
    assert ps.parse_comparison_scores([50, {"score_percent": 60, "pretest_percent": 30}])[0] == [(50.0, None), (60.0, 30.0)]


def test_parse_comparison_scores_rejects_bad_input():
    for bad, frag in (("", "at least one"), ("abc", "not a number"), ("101", "0 to 100"), ("50, -5", "0 to 100"), ([None], "not a number"), ([50] * 501, "At most")):
        rows, err = ps.parse_comparison_scores(bad)
        assert rows is None and frag in err, (bad, err)


def test_admin_adds_lists_and_clears_comparison_scores(client, db, admin_user):
    ah = auth_headers(admin_user)
    assert client.post("/api/pilot/admin/comparison-scores", json={"scores": "55\n60\n65"}, headers=ah).get_json()["added"] == 3
    assert client.post("/api/pilot/admin/comparison-scores", json={"scores": "x"}, headers=ah).status_code == 400
    body = client.get("/api/pilot/admin/comparison-scores", headers=ah).get_json()
    assert body["count"] == 3 and body["scores"][0]["score_percent"] == 55
    assert client.delete("/api/pilot/admin/comparison-scores", headers=ah).get_json()["removed"] == 3
    assert PilotComparisonScore.query.count() == 0


def test_comparison_scores_are_anonymous_and_never_exported_with_identity(client, db, admin_user):
    ps.add_comparison_scores([(60.0, 40.0)])
    assert [c.name for c in PilotComparisonScore.__table__.columns] == ["id", "label", "score_percent", "pretest_percent", "added_at"]


def test_summary_compares_the_app_group_with_the_comparison_group(client, db, admin_user):
    for i, e in enumerate((72, 78, 81, 69, 75, 84)):
        _participant(db, i, exam=e, readiness=e, mastery=e, cohort="pilot")
    ps.add_comparison_scores([(58, None), (61, None), (66, None), (59, None), (63, None), (60, None)])
    s = client.get("/api/pilot/admin/summary", headers=auth_headers(admin_user)).get_json()
    c = s["comparison"]
    assert c["app_group_n"] == 6 and c["comparison_group_n"] == 6 and c["external_scores"] == 6
    assert c["result"]["difference"] > 10 and c["result"]["ci_excludes_zero"] and c["adjusted_for_pretest"] is False
    assert any("NOT adjusted for pre-test" in x for x in s["caveats"])
    assert not any("no comparison group" in x.lower() for x in s["caveats"])


def test_control_students_in_the_app_join_the_comparison_group(client, db, admin_user):
    for i, e in enumerate((70, 74, 78)):
        _participant(db, i, exam=e, cohort="pilot")
    for i, e in enumerate((55, 60, 52), start=10):
        _participant(db, i, exam=e, cohort="control")
    c = client.get("/api/pilot/admin/summary", headers=auth_headers(admin_user)).get_json()["comparison"]
    assert c["app_group_n"] == 3 and c["comparison_group_n"] == 3 and c["result"]["difference"] > 10


def test_summary_without_a_comparison_group_says_so(client, db, admin_user):
    _participant(db, 1, exam=70)
    s = client.get("/api/pilot/admin/summary", headers=auth_headers(admin_user)).get_json()
    assert s["comparison"]["result"] is None
    assert any("no comparison group" in x.lower() for x in s["caveats"]) and any("at least 2 scores" in x for x in s["caveats"])


# ---------------------------------------------------------------- honesty labels
def test_calibration_status_starts_as_insufficient_and_says_how_many_are_needed(app, db):
    c = ps.calibration_status()
    assert c["status"] == "insufficient_calibration_data" and c["n_results"] == 0 and c["needed"] == 30
    assert "0 of 30" in c["message"] and "not measurements" in c["message"]


def test_calibration_status_changes_once_enough_real_results_exist(app, db):
    for i in range(30):
        _participant(db, i, exam=60 + i % 20)
    c = ps.calibration_status()
    assert c["status"] == "compared_with_real_results" and c["n_results"] == 30


def test_risk_and_readiness_answers_carry_the_honest_labels(client, db, student_user):
    unit, (t,) = build_academic(db, student_user, mastery=40, exam_in_days=20)
    h = auth_headers(student_user)
    risk = client.get("/api/intelligence/risk", headers=h).get_json()
    assert "not a probability" in risk["interpretation"] and risk["calibration"]["status"] == "insufficient_calibration_data"
    over = client.get("/api/intelligence/overview", headers=h).get_json()
    assert "not a probability" in over["risk_interpretation"] and over["risk_calibration"]["needed"] == 30
    ready = client.get(f"/api/v13/readiness/{unit.id}", headers=h).get_json()
    assert "not a prediction of your exam mark" in ready["interpretation"] and ready["calibration"]["n_results"] == 0
    wi = client.get(f"/api/v13/readiness/{unit.id}/what-if?extra_minutes=60", headers=h).get_json()
    assert "planning estimate" in wi["interpretation"] and wi["calibration"]["status"] == "insufficient_calibration_data"
    assert client.get("/api/pilot/calibration", headers=h).get_json()["needed"] == 30


# ---------------------------------------------------------------- question screen endpoints
def _questions(db, topic, n=3):
    qs = [Question(topic_id=topic.id, question_text=f"Q{i}?", question_type="descriptive", correct_answer="Normalisation reduces redundancy by organising data into related tables.") for i in range(n)]
    db.session.add_all(qs); db.session.commit()
    return qs


def test_student_lists_their_questions_with_alternatives_and_rubric_and_paginates(client, db, student_user):
    unit, (t,) = build_academic(db, student_user)
    qs = _questions(db, t, 5)
    qs[0].alternative_answers = ["It removes duplication."]; qs[0].rubric = [{"id": "c1", "weight": 1, "keywords": ["redundancy"]}]
    db.session.commit()
    h = auth_headers(student_user)
    body = client.get(f"/api/quiz/topics/{t.id}/questions?page_size=2", headers=h).get_json()
    assert body["total"] == 5 and len(body["questions"]) == 2 and body["questions"][0]["alternative_answers"] == ["It removes duplication."]
    assert body["questions"][0]["rubric"][0]["id"] == "c1" and body["questions"][1]["rubric"] is None
    assert len(client.get(f"/api/quiz/topics/{t.id}/questions?page=3&page_size=2", headers=h).get_json()["questions"]) == 1
    assert client.get(f"/api/quiz/topics/{t.id}/questions", headers=auth_headers(make_user(db, email="nq@t.io"))).status_code == 404


def test_grade_preview_tests_unsaved_changes_and_records_nothing(client, db, student_user):
    from app.models import QuizSession, Response
    unit, (t,) = build_academic(db, student_user)
    q = _questions(db, t, 1)[0]
    h, url = auth_headers(student_user), f"/api/quiz/questions/{q.id}/grade-preview"
    answer = "the column that makes every record distinct"
    base = client.post(url, json={"answer": answer}, headers=h).get_json()
    assert base["recorded"] is False and not base["result"]["is_correct"]
    with_alt = client.post(url, json={"answer": answer, "alternatives": ["The column that makes every record distinct."]}, headers=h).get_json()
    assert with_alt["result"]["is_correct"] and with_alt["result"]["matched_reference"] == 1
    rubric = [{"id": "c1", "weight": 1, "keywords": ["column"], "feedback": "Name the column."}]
    with_rubric = client.post(url, json={"answer": answer, "rubric": rubric}, headers=h).get_json()["result"]
    assert with_rubric["method"] == "rubric" and with_rubric["criteria"][0]["met"]
    assert client.post(url, json={"answer": "x", "rubric": [{"weight": 0, "keywords": ["a"]}]}, headers=h).status_code == 400
    q.refresh = db.session.refresh(q)
    assert q.rubric is None and (q.alternative_answers or []) == []              # nothing was saved
    assert QuizSession.query.count() == 0 and Response.query.count() == 0
    assert client.post(url, json={"answer": "x"}, headers=auth_headers(make_user(db, email="gp@t.io"))).status_code == 404

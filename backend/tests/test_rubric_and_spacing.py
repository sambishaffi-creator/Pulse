"""Two ideas adopted from the ChatGPT prototype, rebuilt for this code base:
rubric grading of descriptive answers, and one session per topic per day when other topics are waiting."""
from datetime import time, timedelta

import pytest

from app.models import Question
from app.services.fuzzy_grader import grade_answer, score_quiz
from app.services.rubric_grader import grade_rubric, validate_rubric
from app.services.scheduler import generate_timetable_from_availability
from app.utils.time_utils import local_today
from tests.conftest import auth_headers, make_user
from tests.test_intelligence import build_academic

MODEL = "Normalisation reduces redundancy by organising data into related tables."
RUBRIC = [
    {"id": "purpose", "weight": 2, "keywords": [["redundancy", "duplication"]], "required_any": ["redundancy", "duplication"],
     "feedback": "Say what normalisation removes: redundancy."},
    {"id": "method", "weight": 1, "keywords": ["tables", ["split", "divide", "organise"]], "feedback": "Explain how: by organising data into tables."},
]


def rub():
    cleaned, err = validate_rubric(RUBRIC)
    assert err is None
    return cleaned


# ------------------------------------------------------------------ rubric grader
def test_full_answer_scores_full_marks_and_names_no_missing_criteria():
    r = grade_rubric("Normalisation removes redundancy by splitting data into tables", rub(), MODEL)
    assert r["confidence"] == 1.0 and r["is_correct"] and r["feedback"] == []


def test_different_spelling_and_synonyms_still_count():
    r = grade_rubric("Normalization cuts duplication by dividing data across tables", rub(), MODEL)
    assert r["is_correct"] and r["confidence"] == 1.0           # ChatGPT's exact-word matcher gave 50 here


def test_missing_criterion_is_reported_with_its_feedback():
    r = grade_rubric("It uses tables to hold data", rub(), MODEL)
    ids = {c["id"]: c for c in r["criteria"]}
    assert not ids["purpose"]["met"] and ids["purpose"]["missing_required_term"]
    assert "Say what normalisation removes: redundancy." in r["feedback"]


def test_required_term_gate_caps_a_criterion():
    r = grade_rubric("tables tables tables split", rub(), MODEL)
    assert {c["id"]: c for c in r["criteria"]}["purpose"]["score"] <= 0.25


def test_negation_cannot_be_used_to_keyword_stuff_a_pass():
    stuffed = "Normalisation does not reduce redundancy and does not split data into tables"
    r = grade_rubric(stuffed, rub(), MODEL)
    assert not r["is_correct"] and r["signals"]["negation_capped"] and r["confidence"] <= 0.5     # two negations do not cancel here
    single = grade_rubric("Normalisation does not reduce redundancy and splits data into tables", rub(), MODEL)
    assert not single["is_correct"] and single["signals"]["negation_capped"]


def test_a_legitimately_negated_answer_gets_partial_credit_and_a_review_flag_not_a_full_pass():
    r = grade_rubric("Normalisation ensures data is not duplicated by dividing it into tables", rub(), MODEL)
    assert r["confidence"] <= 0.5 and r["human_review_recommended"]      # documented trade-off of lexical marking


def test_result_is_flagged_for_human_review_and_empty_answer_scores_zero():
    r = grade_rubric("", rub(), MODEL)
    assert r["human_review_recommended"] and r["confidence"] == 0.0 and not r["is_correct"]


def test_rubric_is_validated_strictly():
    bad = [([], "non-empty"), ("x", "non-empty"), ([{"weight": 0, "keywords": ["a"]}], "weight"),
           ([{"weight": 1, "keywords": []}], "keywords"), ([{"weight": 1, "keywords": [""]}], "real word"),
           ([{"weight": 1, "keywords": ["x" * 90]}], "real word"),
           ([{"id": "a", "weight": 1, "keywords": ["data"]}, {"id": "a", "weight": 1, "keywords": ["data"]}], "Duplicate"),
           ([{"weight": 1, "keywords": ["data"]}] * 9, "At most")]
    for value, fragment in bad:
        cleaned, err = validate_rubric(value)
        assert cleaned is None and fragment in err, (value, err)


def test_grade_answer_keeps_the_better_of_rubric_and_reference_and_adds_feedback():
    exact = grade_answer(MODEL, MODEL, rubric=rub())
    assert exact["is_correct"] and exact["method"] != "rubric" or exact["confidence"] >= 0.95
    worded = grade_answer("Normalization cuts duplication by dividing data across tables", MODEL, rubric=rub())
    assert worded["is_correct"] and worded["method"] == "rubric"
    partial = grade_answer("It uses tables to hold data", MODEL, rubric=rub())
    assert partial["feedback"] and not partial["is_correct"]
    no_rubric = grade_answer("Normalization cuts duplication by dividing data across tables", MODEL)
    assert "criteria" not in no_rubric


def test_score_quiz_accepts_four_item_pairs():
    out = score_quiz([("x", "x"), ("Normalization cuts duplication by dividing data across tables", MODEL, [], rub())])
    assert all(r["is_correct"] for r in out["results"])


def test_rubric_endpoint_owner_only_validates_and_clears(client, db, student_user):
    unit, (t,) = build_academic(db, student_user)
    q = Question(topic_id=t.id, question_text="What is normalisation?", question_type="descriptive", correct_answer=MODEL)
    db.session.add(q); db.session.commit()
    url, h = f"/api/quiz/questions/{q.id}/rubric", auth_headers(student_user)
    assert client.put(url, json={"rubric": [{"weight": 0, "keywords": ["a"]}]}, headers=h).status_code == 400
    assert client.put(url, json={"rubric": RUBRIC}, headers=h).status_code == 200
    db.session.refresh(q)
    assert q.rubric[0]["id"] == "purpose"
    assert client.put(url, json={"rubric": RUBRIC}, headers=auth_headers(make_user(db, email="r2@t.io"))).status_code == 404
    assert client.put(url, json={"rubric": None}, headers=h).get_json()["rubric"] is None


# ------------------------------------------------------------------ per-day spacing
def _topics(n, mastery=20, days=30):
    t = local_today()
    return [{"topic_id": i + 1, "topic_name": f"T{i + 1}", "mastery": mastery, "exam_date": t + timedelta(days=days),
             "difficulty_level": "Medium"} for i in range(n)]


def test_a_day_mixes_topics_instead_of_repeating_one():
    windows = [{"day_of_week": d, "start_time": time(18), "end_time": time(20, 15)} for d in range(7)]   # 3 sessions a day
    entries = generate_timetable_from_availability(_topics(3), windows, session_minutes=45, weeks=1)
    by_day = {}
    for e in entries:
        by_day.setdefault(e["scheduled_date"], []).append(e["topic_id"])
    assert entries and all(len(v) == len(set(v)) for v in by_day.values() if len(v) <= 3)


def test_spacing_never_reduces_the_number_of_sessions_placed():
    windows = [{"day_of_week": d, "start_time": time(18), "end_time": time(21)} for d in range(7)]
    spaced = generate_timetable_from_availability(_topics(2), windows, session_minutes=45, weeks=1)
    assert len(spaced) >= 8
    per_topic = {}
    for e in spaced:
        per_topic[e["topic_id"]] = per_topic.get(e["topic_id"], 0) + 1
    assert set(per_topic) == {1, 2}


def test_a_single_topic_may_still_fill_a_day():
    windows = [{"day_of_week": d, "start_time": time(18), "end_time": time(20, 15)} for d in range(7)]
    entries = generate_timetable_from_availability(_topics(1, mastery=5), windows, session_minutes=45, weeks=1)
    days = {}
    for e in entries:
        days[e["scheduled_date"]] = days.get(e["scheduled_date"], 0) + 1
    assert entries and max(days.values()) > 1

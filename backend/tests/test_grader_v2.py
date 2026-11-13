"""Item 6: several correct answers per question, and wider synonym coverage."""
from app.services.fuzzy_grader import grade_answer, score_quiz
from app.services.text_similarity import SYNONYMS
from app.models import Question
from tests.conftest import auth_headers
from tests.test_intelligence import build_academic

PRIMARY = "A primary key uniquely identifies each row in a table."
ALT = "The column that makes every record distinct."


def test_a_differently_worded_correct_answer_fails_without_an_alternative_and_passes_with_one():
    student = "the column that makes every record distinct"
    assert grade_answer(student, PRIMARY)["confidence"] < grade_answer(student, PRIMARY, [ALT])["confidence"]
    ok = grade_answer(student, PRIMARY, [ALT])
    assert ok["is_correct"] and ok["matched_reference"] == 1 and ok["matched_text"] == ALT


def test_primary_answer_still_matches_the_primary_reference():
    r = grade_answer(PRIMARY, PRIMARY, [ALT])
    assert r["is_correct"] and r["matched_reference"] == 0 and r["references_checked"] == 2


def test_alternatives_do_not_make_wrong_answers_correct():
    assert not grade_answer("a foreign key refers to another table", PRIMARY, [ALT])["is_correct"]


def test_negation_guard_still_applies_to_alternatives():
    assert not grade_answer("normalisation does not reduce redundancy", "Normalisation reduces redundancy.", ["It cuts duplication."])["is_correct"]


def test_score_quiz_accepts_two_and_three_item_pairs():
    out = score_quiz([("x", "x"), ("the column that makes every record distinct", PRIMARY, [ALT])])
    assert all(r["is_correct"] for r in out["results"]) and out["percentage"] > 80


def test_synonym_table_is_wide_and_symmetric():
    assert len(SYNONYMS) >= 250
    for a, bs in list(SYNONYMS.items())[:80]:
        assert all(a in SYNONYMS[b] for b in bs)
    assert "record" in SYNONYMS["row"]
    assert "attribute" in SYNONYMS["column"] and "customer" in SYNONYMS["client"]


def test_new_synonyms_let_reworded_answers_through():
    assert grade_answer("Each record in a relation has a unique attribute", "Each row in a table has a distinct column")["confidence"] > 0.5


def test_student_can_add_alternatives_to_their_own_question_only(client, db, student_user):
    from tests.conftest import make_user
    unit, (t,) = build_academic(db, student_user)
    q = Question(topic_id=t.id, question_text="Define PK", question_type="definition", correct_answer=PRIMARY)
    db.session.add(q); db.session.commit()
    url = f"/api/quiz/questions/{q.id}/alternatives"
    r = client.put(url, json={"alternatives": [ALT, ALT, PRIMARY, "  "]}, headers=auth_headers(student_user))
    assert r.status_code == 200 and r.get_json()["alternatives"] == [ALT]
    assert client.put(url, json={"alternatives": [str(i) for i in range(9)]}, headers=auth_headers(student_user)).status_code == 400
    other = make_user(db, email="o@x.io")
    assert client.put(url, json={"alternatives": ["x"]}, headers=auth_headers(other)).status_code == 404

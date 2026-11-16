"""Grader defects found by the handover review: each one is pinned here so it cannot come back."""
import pytest

from app.services.fuzzy_grader import (ACCEPT, BORDERLINE_HIGH, BORDERLINE_LOW, CREDIT_FLOOR, CREDIT_FULL, _CEILING,
                                       aggregate_percentage, credit_for, grade_answer, score_quiz)
from app.services.text_similarity import has_antonym_conflict, stem_tokens, tokenize

PK = "A primary key uniquely identifies each row in a table."


def test_a_perfect_answer_is_exactly_one_hundred_percent():
    assert grade_answer(PK, PK)["confidence"] == 1.0
    assert score_quiz([(PK, PK)] * 3)["percentage"] == 100.0           # a perfect quiz used to score 87.4%
    assert 0.85 < _CEILING < 0.90                                       # the measured ceiling of the raw rule base


def test_an_unrelated_answer_earns_nothing_not_a_third_of_a_mark():
    q = score_quiz([("Cambridge", "Paris")])
    assert q["percentage"] == 0.0 and not q["results"][0]["is_correct"]    # it used to earn 35%
    assert score_quiz([("banana", "Normalisation reduces redundancy")] * 4)["percentage"] == 0.0


@pytest.mark.parametrize("reference", ["", "   ", "The", "It is the", "A the of"])
def test_a_reference_with_no_content_words_cannot_accept_any_answer(reference):
    g = grade_answer("completely unrelated nonsense answer", reference)
    assert not g["is_correct"] and g["confidence"] == 0.0
    assert g["signals"].get("reference_has_no_keywords") is True


def test_a_filler_only_reference_still_accepts_an_exact_match():
    assert grade_answer("it is the", "It is the")["is_correct"]
    assert not grade_answer("", "It is the")["is_correct"]


def test_paraphrases_are_accepted_and_contradictions_are_not():
    assert grade_answer("It is a unique identifier for every row in a table", PK)["is_correct"]          # was 0.585: rejected
    assert not grade_answer("It allows duplicate records in the table", PK)["is_correct"]                # was accepted
    assert not grade_answer("A foreign key links two tables", PK)["is_correct"]


def test_adverbs_stem_to_their_adjective():
    assert stem_tokens(tokenize("uniquely")) == stem_tokens(tokenize("unique"))
    from app.services.text_similarity import porter_stem
    assert stem_tokens(["nicely"]) == [porter_stem("nicely")]            # short words get only the normal stemming (under 7 letters)


def test_contrasting_two_words_is_not_a_contradiction_but_replacing_one_is():
    assert not has_antonym_conflict("a unique key never allows duplicate values", "a key that holds duplicate values")   # mentions both
    assert not has_antonym_conflict("a primary key differs from a foreign key", "a primary key identifies a row")
    assert has_antonym_conflict("a foreign key identifies a row", "a primary key identifies a row")
    assert has_antonym_conflict("mitosis makes two cells", "meiosis makes two cells")


def test_credit_is_a_straight_line_between_the_floor_and_full_marks():
    r = lambda c: {"confidence": c}
    assert credit_for(r(CREDIT_FLOOR - 0.01)) == 0.0 and credit_for(r(CREDIT_FULL + 0.05)) == 1.0
    assert credit_for(r((CREDIT_FLOOR + CREDIT_FULL) / 2)) == pytest.approx(0.5)
    assert credit_for({"method": "ai", "is_correct": True}) == 1.0
    assert credit_for({"method": "ai", "is_correct": False, "partial": True}) == 0.5
    assert credit_for({"method": "ai", "is_correct": False, "partial": False}) == 0.0
    assert credit_for({"method": "rubric", "confidence": 0.6}) == 0.6
    assert aggregate_percentage([r(1.0), r(0.1)]) == 50.0 and aggregate_percentage([]) == 0.0


def test_the_boundaries_are_ordered_sensibly():
    assert 0 < CREDIT_FLOOR < ACCEPT < CREDIT_FULL < 1 and BORDERLINE_LOW < ACCEPT < BORDERLINE_HIGH


def test_every_result_says_how_it_was_marked():
    assert grade_answer(PK, PK)["method"] == "reference"

"""
Tests for app.services.fuzzy_grader / text_similarity.

These lock in the specific edge cases found and fixed during development
(see REPORT.docx and the conversation history) so a future change to the
fuzzy rule base can't silently reintroduce them.
"""
import pytest
from app.services.fuzzy_grader import grade_answer
from app.services.text_similarity import porter_stem, has_negation_mismatch, has_antonym_conflict


class TestExactAndTypoMatching:
    def test_exact_match_is_correct(self):
        result = grade_answer("Transmission Control Protocol", "Transmission Control Protocol")
        assert result["is_correct"] is True
        assert result["confidence"] > 0.8

    def test_case_insensitive_match_is_correct(self):
        result = grade_answer("transmission control protocol", "Transmission Control Protocol")
        assert result["is_correct"] is True

    def test_typos_still_recognised(self):
        result = grade_answer("Transmision Contrl Protocl", "Transmission Control Protocol")
        assert result["is_correct"] is True

    def test_paraphrase_still_recognised(self):
        result = grade_answer("It's a protocol for controlling transmission", "Transmission Control Protocol")
        assert result["is_correct"] is True

    def test_wrong_answer_is_rejected(self):
        result = grade_answer("Random Access Memory", "Transmission Control Protocol")
        assert result["is_correct"] is False

    def test_blank_answer_is_rejected(self):
        result = grade_answer("", "Transmission Control Protocol")
        assert result["is_correct"] is False
        assert result["confidence"] == 0.0


class TestNumberWordEquivalence:
    def test_digit_matches_word_form(self):
        assert grade_answer("4", "four")["is_correct"] is True

    def test_word_matches_digit_form(self):
        assert grade_answer("four", "4")["is_correct"] is True

    def test_wrong_number_still_rejected(self):
        assert grade_answer("3", "four")["is_correct"] is False


class TestStemming:
    def test_stem_normalizes_verb_forms(self):
        assert porter_stem("processing") == porter_stem("process")
        assert porter_stem("processed") == porter_stem("process")

    def test_different_tense_still_graded_correct(self):
        result = grade_answer("processing data", "process data")
        assert result["is_correct"] is True


class TestNegationAndAntonyms:
    def test_grammatical_negation_flips_grade(self):
        result = grade_answer("it does not reduce redundancy", "normalisation reduces redundancy")
        assert result["is_correct"] is False
        assert result["signals"]["negation_mismatch"] is True

    def test_antonym_flips_grade(self):
        result = grade_answer("normalisation increases redundancy", "normalisation reduces redundancy")
        assert result["is_correct"] is False
        assert result["signals"]["antonym_conflict"] is True

    def test_matching_statement_not_flagged(self):
        assert has_negation_mismatch("reduces redundancy", "reduces redundancy") is False
        assert has_antonym_conflict("reduces redundancy", "reduces redundancy") is False

    def test_comparative_antonym_detected(self):
        result = grade_answer("this makes queries slower", "this makes queries faster")
        assert result["is_correct"] is False


class TestMultiItemPartialCredit:
    CORRECT = "designing, launching, and running a new business"

    def test_all_items_present_is_correct(self):
        result = grade_answer("designing launching and running a new business", self.CORRECT)
        assert result["is_correct"] is True

    def test_partial_items_still_reasonably_scored(self):
        result = grade_answer("designing a new business", self.CORRECT)
        # Only 1 of 3 items - shouldn't be full credit, but shouldn't be
        # scored as a total non-match either.
        assert 0.0 < result["confidence"] < 0.9

    def test_unrelated_answer_scores_low(self):
        result = grade_answer("something totally unrelated", self.CORRECT)
        assert result["is_correct"] is False

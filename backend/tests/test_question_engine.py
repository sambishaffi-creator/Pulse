"""
Tests for app.services.question_engine.

Several of these are direct regression tests for bugs found while manually
testing the running application (see the conversation history / REPORT.docx)
- the over-matching definition regex, the missing-space sentence-merge
bug, and the RAM/TCP false-duplicate bug in particular should never come
back silently.
"""
from app.services.question_engine import generate_questions, _split_sentences


class TestRegexOverMatchingFix:
    def test_subordinate_clause_does_not_become_a_question(self):
        """Regression test: 'Organizations also scan when they are hiring...'
        used to produce the nonsense question 'What is Organizations also
        scan when they?'."""
        text = "Organizations also scan when they are hiring to identify potential candidates for future roles."
        questions = generate_questions(text)
        for q in questions:
            assert "scan when they" not in q["question_text"].lower()


class TestSentenceSplittingFix:
    def test_missing_space_after_period_is_repaired(self):
        """Regression test: a PDF-extraction artefact where two sentences
        run together with no space after the period used to produce one
        garbled merged question."""
        text = "The Entrepreneurial Process typically involves four stages.A business opportunity thus requires careful evaluation."
        sentences = _split_sentences(text)
        assert len(sentences) == 2
        assert sentences[0].endswith("four stages.")
        assert sentences[1].startswith("A business opportunity")


class TestDeduplicationFix:
    def test_different_acronyms_are_not_treated_as_duplicates(self):
        """Regression test: 'What does TCP stand for?' and 'What does RAM
        stand for?' share almost the same template and used to be
        wrongly flagged as duplicates of each other."""
        text = "TCP stands for Transmission Control Protocol.\nRAM stands for Random Access Memory."
        questions = generate_questions(text)
        answers = {q["correct_answer"] for q in questions}
        assert "Transmission Control Protocol" in answers
        assert "Random Access Memory" in answers


class TestNewQuestionTypes:
    def test_scenario_question_generated_from_causal_sentence(self):
        text = "Weak password policies often lead to increased risk of account compromise."
        questions = generate_questions(text)
        types = {q["question_type"] for q in questions}
        assert "scenario" in types

    def test_list_question_generated_from_enumeration(self):
        text = ("The four stages of the entrepreneurial process include idea generation, "
                "opportunity evaluation, planning, and execution.")
        questions = generate_questions(text)
        types = {q["question_type"] for q in questions}
        assert "list" in types

    def test_comparison_question_generated(self):
        text = "TCP is more reliable than UDP for critical transfers."
        questions = generate_questions(text)
        types = {q["question_type"] for q in questions}
        assert "comparison" in types

    def test_pronoun_resolution_recovers_explanation(self):
        text = "Normalisation is the process of organising data to reduce redundancy. It is used to eliminate duplicate records in a table."
        questions = generate_questions(text)
        explanation_questions = [q for q in questions if q["question_type"] == "explanation"]
        assert len(explanation_questions) >= 1
        assert "normalisation" in explanation_questions[0]["question_text"].lower()


class TestQualityFiltering:
    def test_fragment_sentences_are_discarded(self):
        text = "Yes. No. Ok."
        questions = generate_questions(text)
        assert questions == []

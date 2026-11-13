"""
Fuzzy grading engine.

Rather than a brittle exact-string-match ("correct" only if the answer is
character-for-character identical), this engine combines THREE independent
similarity signals:

    1. Edit-distance ratio      (levenshtein_ratio)   - catches typos / minor
       wording changes.
    2. Token/keyword overlap    (token_overlap_ratio) - catches reordered or
       partially-restated answers, with synonym awareness.
    3. Keyword recall           (keyword_recall)      - checks whether the
       *important* words from the stored answer were actually used.

Each signal is fuzzified into linguistic terms (poor/fair/good/excellent)
and combined with a small Mamdani rule base to produce a single
"correctness confidence" in [0, 1]. This lets the grader award full credit,
partial credit, or no credit - rather than the binary right/wrong an exact
string match would give - while remaining 100% rule-based and explainable
(no ML/AI model is trained or used).
"""
from app.services.text_similarity import (
    levenshtein_ratio, token_overlap_ratio, keyword_recall,
    has_negation_mismatch, has_antonym_conflict, multi_item_recall,
)
from app.services.fuzzy_logic import triangular, trapezoidal, centroid_defuzzify

# Fuzzy sets shared by all three input signals (each signal lives in [0,1]
# so the same membership functions can be reused).
def _poor(x):
    return trapezoidal(x, -0.1, 0.0, 0.15, 0.4)


def _fair(x):
    return triangular(x, 0.2, 0.45, 0.7)


def _good(x):
    return triangular(x, 0.55, 0.75, 0.9)


def _excellent(x):
    return trapezoidal(x, 0.8, 0.92, 1.0, 1.1)


def _fuzzify(x):
    return {"poor": _poor(x), "fair": _fair(x), "good": _good(x), "excellent": _excellent(x)}


# Output singleton positions on a 0-100 "correctness confidence" scale.
_OUTPUT = {"reject": 5, "weak": 35, "partial": 60, "strong": 82, "full": 97}


def _grade_single(student_answer: str, correct_answer: str) -> dict:
    """
    Returns a dict:
        {
          "confidence": float in [0,1],     # fuzzy correctness confidence
          "is_correct": bool,                # confidence >= acceptance threshold
          "signals": {...}                   # the three raw similarity scores (for transparency/debugging)
        }
    """
    if not student_answer or not student_answer.strip():
        return {"confidence": 0.0, "is_correct": False, "signals": {"edit": 0.0, "overlap": 0.0, "recall": 0.0}}

    edit = levenshtein_ratio(student_answer, correct_answer)
    overlap = token_overlap_ratio(student_answer, correct_answer)
    recall = keyword_recall(student_answer, correct_answer)

    # If the correct answer is itself a list ("designing, launching, and
    # running a new business"), score partial credit per-item rather than
    # treating the whole phrase as one all-or-nothing blob - a student who
    # names 2 of 3 items deserves more credit than one who names none.
    list_recall = multi_item_recall(student_answer, correct_answer)
    if list_recall is not None:
        recall = max(recall, list_recall)

    edit_m = _fuzzify(edit)
    overlap_m = _fuzzify(overlap)
    recall_m = _fuzzify(recall)

    activations = []

    # --- Rule base (each rule: IF signals THEN output singleton, weight = min(memberships)) ---
    # High-confidence "full credit" rules: any two signals excellent, or all three good+.
    activations.append((_OUTPUT["full"], min(edit_m["excellent"], recall_m["excellent"])))
    activations.append((_OUTPUT["full"], min(overlap_m["excellent"], recall_m["excellent"])))
    activations.append((_OUTPUT["full"], min(edit_m["good"], overlap_m["good"], recall_m["good"])))

    # Strong: recall is excellent (right keywords used) even if phrasing differs.
    activations.append((_OUTPUT["strong"], recall_m["excellent"]))
    activations.append((_OUTPUT["strong"], min(overlap_m["good"], recall_m["good"])))
    activations.append((_OUTPUT["strong"], min(edit_m["good"], recall_m["fair"])))

    # Partial: some overlap or recall, but not conclusive - award partial credit
    # rather than marking flatly wrong.
    activations.append((_OUTPUT["partial"], min(recall_m["fair"], overlap_m["fair"])))
    activations.append((_OUTPUT["partial"], recall_m["good"]))
    activations.append((_OUTPUT["partial"], min(edit_m["fair"], overlap_m["fair"])))

    # Weak: only faint similarity detected.
    activations.append((_OUTPUT["weak"], min(recall_m["fair"], overlap_m["poor"])))
    activations.append((_OUTPUT["weak"], min(edit_m["fair"], recall_m["poor"])))

    # Reject: everything indicates no meaningful match.
    activations.append((_OUTPUT["reject"], min(edit_m["poor"], overlap_m["poor"], recall_m["poor"])))

    crisp_0_100 = centroid_defuzzify(activations, domain_min=0, domain_max=100, steps=101)
    confidence = crisp_0_100 / 100.0

    # Negation override: if the two answers disagree in negation parity
    # (e.g. one says "reduces redundancy", the other "increases
    # redundancy"), they are very likely making opposite claims regardless
    # of how similar the surrounding words are - cap confidence low rather
    # than let word-overlap alone carry the grade.
    negation_flagged = has_negation_mismatch(student_answer, correct_answer)
    antonym_flagged = has_antonym_conflict(student_answer, correct_answer)
    if negation_flagged or antonym_flagged:
        confidence = min(confidence, 0.25)

    # Acceptance threshold: >=0.55 counts as "correct". This intentionally
    # sits between "partial" (60) and rewards keyword-recall-heavy answers,
    # matching how a lenient-but-fair human grader would mark short-answer
    # revision questions.
    is_correct = confidence >= 0.55

    return {
        "confidence": round(confidence, 3),
        "is_correct": is_correct,
        "signals": {
            "edit": round(edit, 3), "overlap": round(overlap, 3), "recall": round(recall, 3),
            "negation_mismatch": negation_flagged, "antonym_conflict": antonym_flagged,
        },
    }


def grade_answer(student_answer: str, correct_answer: str, alternatives=None, rubric=None) -> dict:
    """Grade against the primary answer AND every accepted alternative; the best match wins.

    Two correct answers worded differently are both correct, so each is a reference.  The
    result says which reference matched (`matched_reference`: 0 = primary) and its text.
    """
    refs = [correct_answer] + [a for a in (alternatives or []) if a and str(a).strip()]
    best, best_i = None, 0
    for i, ref in enumerate(refs):
        res = _grade_single(student_answer, ref)
        if best is None or res["confidence"] > best["confidence"]:
            best, best_i = res, i
    best["matched_reference"] = best_i
    best["matched_text"] = refs[best_i]
    best["references_checked"] = len(refs)
    if rubric:
        # A rubric is the author's own statement of what a good answer contains; the better of the two
        # marks stands, and the criterion-by-criterion feedback is kept either way.
        from app.services.rubric_grader import grade_rubric
        rub = grade_rubric(student_answer, rubric, model_answer=correct_answer)
        best["criteria"], best["feedback"] = rub["criteria"], rub["feedback"]
        best["human_review_recommended"] = True
        if rub["confidence"] > best["confidence"]:
            best["signals"] = {**best["signals"], **rub["signals"]}
            best["confidence"], best["is_correct"], best["method"] = rub["confidence"], rub["is_correct"], "rubric"
    return best


def score_quiz(pairs) -> dict:
    """
    pairs: list of (student_answer, correct_answer[, alternatives[, rubric]]).
    Returns overall percentage score plus per-question grading detail.
    """
    results = [grade_answer(p[0], p[1], p[2] if len(p) > 2 else None, p[3] if len(p) > 3 else None) for p in pairs]
    return {"percentage": aggregate_percentage(results), "results": results}


def aggregate_percentage(results) -> float:
    """Overall percentage. Partial credit contributes proportionally to its confidence
    rather than an all-or-nothing point, giving a fairer aggregate percentage."""
    if not results:
        return 0.0
    total = sum(r["confidence"] if r["confidence"] > 0.3 else 0.0 for r in results)
    return round((total / len(results)) * 100, 2)

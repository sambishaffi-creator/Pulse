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
    tokenize,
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


def _raw_confidence(edit, overlap, recall):
    """The Mamdani rule base on the three signals. Its output tops out below 1.0 because the output singletons
    are spread over 0..100 and defuzzification averages them, so the best possible raw value is measured
    once (_CEILING) and used to scale every result: a perfect answer must be exactly 1.0."""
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
    return crisp_0_100 / 100.0


_CEILING = _raw_confidence(1.0, 1.0, 1.0)      # about 0.8735; measured, not assumed

# Marking boundaries (all on the normalised 0..1 confidence scale).
ACCEPT = 0.63            # at or above: counts as correct (the old 0.55 raw boundary, rescaled by the ceiling)
CREDIT_FLOOR = 0.50      # below this an answer earns nothing ("Cambridge" for "Paris" used to earn 35%)
CREDIT_FULL = 0.90       # at or above this an answer earns full credit
BORDERLINE_LOW, BORDERLINE_HIGH = 0.40, 0.86   # an optional second opinion is asked for answers in this band


def credit_for(result) -> float:
    """Credit (0..1) one answer contributes to a quiz total: a straight-line ramp between CREDIT_FLOOR and
    CREDIT_FULL for word-based marks; the judge's verdict for AI-checked answers; the rubric score for rubric marks."""
    method = result.get("method")
    if method == "ai":
        return 1.0 if result.get("is_correct") else 0.5 if result.get("partial") else 0.0
    conf = float(result.get("confidence", 0.0))
    if method == "rubric":
        return max(0.0, min(1.0, conf))
    return max(0.0, min(1.0, (conf - CREDIT_FLOOR) / (CREDIT_FULL - CREDIT_FLOOR)))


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

    if not tokenize(correct_answer):
        # A reference with no content words (empty, or only fillers such as "The" or "It is the") would make
        # keyword recall vacuously perfect and accept ANY answer. Only an exact match can be trusted then.
        same = " ".join(student_answer.lower().split()) == " ".join(str(correct_answer).lower().split()) and bool(str(correct_answer).strip())
        return {"confidence": 1.0 if same else 0.0, "is_correct": same,
                "signals": {"edit": 1.0 if same else 0.0, "overlap": 0.0, "recall": 0.0, "reference_has_no_keywords": True}}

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

    confidence = min(1.0, _raw_confidence(edit, overlap, recall) / _CEILING)

    # Negation override: if the two answers disagree in negation parity
    # (e.g. one says "reduces redundancy", the other "increases
    # redundancy"), they are very likely making opposite claims regardless
    # of how similar the surrounding words are - cap confidence low rather
    # than let word-overlap alone carry the grade.
    negation_flagged = has_negation_mismatch(student_answer, correct_answer)
    antonym_flagged = has_antonym_conflict(student_answer, correct_answer)
    if negation_flagged or antonym_flagged:
        confidence = min(confidence, 0.25)

    # Acceptance threshold: ACCEPT (0.63 on the normalised scale, the same boundary as the old 0.55 raw) counts as "correct". This intentionally
    # sits between "partial" (60) and rewards keyword-recall-heavy answers,
    # matching how a lenient-but-fair human grader would mark short-answer
    # revision questions.
    is_correct = confidence >= ACCEPT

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
    best["method"] = "reference"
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
    """Overall percentage: the mean of each answer's credit_for(). Partial credit counts in proportion, and
    answers below CREDIT_FLOOR earn nothing, so a quiz of unrelated answers cannot add up to a respectable score."""
    if not results:
        return 0.0
    return round(sum(credit_for(r) for r in results) / len(results) * 100, 2)

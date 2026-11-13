"""RG - Rubric Grader, for multi-part descriptive answers.

Idea adopted from the ChatGPT prototype (its MRFG): mark a long answer against a list of weighted
criteria and say which ones were missed.  It is rebuilt here to match words properly instead of exactly:
words are compared by stem, synonyms count, and British/American spellings (-ise/-ize) are treated as the
same, so "Normalization cuts duplication" can satisfy a criterion written as "normalisation ... redundancy".

Rubric: [{"id", "weight", "keywords": ["term" | ["alt1", "alt2"], ...], "required_any": ["term", ...], "feedback"}]
  - a criterion's score is the share of its keyword groups that appear in the answer (a group is met by any one of its alternatives)
  - required_any is a gate: if none of those terms appear, the criterion scores at most 25%
Answer score = weighted mean of the criteria.

It is lexical evidence, not understanding, so two guards protect it:
  - negation: an answer with more negation words than the model answer (or opposite negation parity) is capped
    at 50%. A double negative such as "does not reduce ... and does not split ..." is NOT harmless here, because
    keyword matching cannot see that the claim is backwards. The cost: a legitimately negated answer
    ("data is not duplicated") gets partial credit and a review flag instead of a full pass.
  - the result is flagged for human review
"""
import re

from app.services.text_similarity import has_negation_mismatch, negation_count, porter_stem, synonym_expand, tokenize

PASS_FRACTION = 0.55          # same boundary the single-reference grader uses
GATE_CAP = 0.25
NEGATION_CAP = 0.50          # just below the pass mark: partial credit and a review flag, never a full pass
MAX_CRITERIA, MAX_KEYWORDS, MAX_TEXT = 8, 10, 80

_IZ = re.compile(r"iz(e|ed|es|ing|ation|ations|er|ers)$")


def _uk(word):
    """organize -> organise, normalization -> normalisation (one spelling for matching)."""
    return _IZ.sub(r"is\1", word)


def _stems(words):
    return {porter_stem(_uk(w)) if w.isalpha() else w for w in words}


def _answer_stems(answer):
    tokens = [_uk(t) for t in tokenize(answer)]
    return _stems(synonym_expand(tokens))


def _phrase_stems(phrase):
    return _stems(tokenize(str(phrase)))


def _group_met(group, answer_stems):
    options = group if isinstance(group, (list, tuple)) else [group]
    for option in options:
        needed = _phrase_stems(option)
        if needed and needed <= answer_stems:
            return True
    return False


def validate_rubric(rubric):
    """Return (cleaned_rubric, error). Strict, because a rubric is typed in by a person."""
    if not isinstance(rubric, list) or not rubric:
        return None, "A rubric must be a non-empty list of criteria."
    if len(rubric) > MAX_CRITERIA:
        return None, f"At most {MAX_CRITERIA} criteria."
    cleaned, seen = [], set()
    for i, c in enumerate(rubric):
        if not isinstance(c, dict):
            return None, f"Criterion {i + 1} must be an object."
        try:
            weight = float(c.get("weight", 1))
        except (TypeError, ValueError):
            return None, f"Criterion {i + 1}: weight must be a number."
        if not 0 < weight <= 100:
            return None, f"Criterion {i + 1}: weight must be above 0 and at most 100."
        keywords = c.get("keywords")
        if not isinstance(keywords, list) or not keywords or len(keywords) > MAX_KEYWORDS:
            return None, f"Criterion {i + 1}: give 1 to {MAX_KEYWORDS} keywords."
        groups = []
        for k in keywords:
            opts = k if isinstance(k, list) else [k]
            opts = [str(o).strip() for o in opts if str(o).strip()]
            if not opts or any(len(o) > MAX_TEXT for o in opts) or not any(_phrase_stems(o) for o in opts):
                return None, f"Criterion {i + 1}: every keyword needs at least one real word (max {MAX_TEXT} characters)."
            groups.append(opts if len(opts) > 1 else opts[0])
        required = [str(r).strip() for r in (c.get("required_any") or []) if str(r).strip()]
        if len(required) > MAX_KEYWORDS or any(len(r) > MAX_TEXT for r in required):
            return None, f"Criterion {i + 1}: too many or too long required terms."
        cid = str(c.get("id") or f"c{i + 1}")[:40]
        if cid in seen:
            return None, f"Duplicate criterion id '{cid}'."
        seen.add(cid)
        cleaned.append({"id": cid, "weight": weight, "keywords": groups, "required_any": required,
                        "feedback": str(c.get("feedback") or "")[:240]})
    return cleaned, None


def grade_rubric(answer, rubric, model_answer=None):
    """Mark `answer` against a validated rubric. Returns a grader-compatible result dict."""
    answer = answer or ""
    stems = _answer_stems(answer)
    total = sum(c["weight"] for c in rubric)
    criteria, earned = [], 0.0
    for c in rubric:
        met = [g for g in c["keywords"] if _group_met(g, stems)]
        recall = len(met) / len(c["keywords"])
        gate = (not c.get("required_any")) or any(_group_met(r, stems) for r in c["required_any"])
        score = recall if gate else min(recall, GATE_CAP)
        earned += score * c["weight"]
        criteria.append({"id": c["id"], "score": round(score, 3), "weight": c["weight"], "met": score >= 0.999,
                         "missing_required_term": not gate,
                         "feedback": "" if score >= 0.999 else (c.get("feedback") or "")})
    fraction = earned / total if total else 0.0
    negation_capped = bool(model_answer) and fraction > NEGATION_CAP and (
        has_negation_mismatch(answer, model_answer) or negation_count(answer) > negation_count(model_answer))
    if negation_capped:
        fraction = NEGATION_CAP
    return {
        "confidence": round(fraction, 3), "is_correct": fraction >= PASS_FRACTION,
        "signals": {"method": "rubric", "negation_capped": negation_capped},
        "method": "rubric", "criteria": criteria,
        "feedback": [x["feedback"] for x in criteria if x["feedback"]],
        "human_review_recommended": True,
    }

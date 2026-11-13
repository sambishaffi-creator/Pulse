"""
Automated Question Generation engine (FR-QGEN-01..06).

Stage 1 - Rule-based extraction:
    Regular-expression patterns identify five categories of sentence in the
    extracted note text: acronym/definition expansions, "X is Y" definitions,
    explanatory/causal sentences, scenario/applied sentences ("If X, Y" or
    "X leads to/causes Y"), and fact/recall sentences containing a number,
    date, or named entity. This extends Appendix D of the SDS (which
    specified four categories) with a fifth, scenario-style category that
    asks a student to apply a concept to a described situation rather than
    just recite a definition, while remaining fully rule-based.

Stage 2 - Fuzzy quality ranking:
    Not every sentence that matches a pattern makes a *good* question
    (e.g. it might be too short, too long, or a stray fragment). Rather than
    a hard-coded "sentence length must be between X and Y words" rule, a
    small fuzzy inference system scores each candidate on three fuzzified
    features - length, keyword density, position in the document - and
    combines them into a single quality score in [0, 1] using the same
    Mamdani-style approach as the grader. Only candidates above a quality
    threshold are kept. This is the fuzzy/rule-based equivalent of the
    statistical question-ranking approach described by Heilman & Smith
    (2010) referenced in the SRS, without using any trained ML model.

Stage 3 - Fuzzy deduplication:
    Newly generated questions are compared against already-stored questions
    for the same topic using text similarity; near-duplicates (e.g. generated
    twice because a student re-uploaded overlapping notes) are dropped
    (FR-QGEN-04).
"""
import re
import hashlib
from app.services.text_similarity import levenshtein_ratio, tokenize, stem_tokens, is_list_style_answer
from app.services.fuzzy_logic import triangular, trapezoidal, centroid_defuzzify

# ---------------------------------------------------------------------------
# Stage 1: rule-based sentence splitting & pattern matching
# ---------------------------------------------------------------------------

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9])")

_ACRONYM_RE = re.compile(
    r"\b(?P<acronym>[A-Z]{2,6})\s+stands\s+for\s+(?P<expansion>[A-Z][A-Za-z ,/-]{2,80})", re.IGNORECASE
)

# The term/concept captures below are deliberately bounded to at most 4 words
# (1 required + up to 3 more). Without this bound, a non-greedy ".+?" will
# happily stretch across an entire subordinate clause to reach the *first*
# occurrence of "is"/"are" anywhere in the sentence - e.g. matching
# "Organizations also scan when they" as the "term" in a sentence like
# "Organizations also scan when they are hiring...". Bounding word count
# forces the match back to a genuine short subject noun phrase.
_DEFINITION_RE = re.compile(
    r"^(?P<term>[A-Z][A-Za-z0-9\-]*(?:\s+[A-Za-z0-9\-]+){0,3})\s+(?:is|are|refers to|means)\s+"
    r"(?P<definition>(?:a|an|the)\s+.{5,200}|.{5,200})$"
)

_EXPLANATION_RE = re.compile(
    r"(?P<concept>[A-Z][A-Za-z0-9\-]*(?:\s+[A-Za-z0-9\-]+){0,3})\s+"
    r"(?:is used to|are used to|occurs when|happens when|is caused by|are caused by)\s+(?P<reason>.{5,200})",
    re.IGNORECASE,
)

# --- Scenario questions (new question type, beyond definition/explanation/
# recall) -----------------------------------------------------------------
# These target conditional and causal sentences - "If X, Y", or
# "X leads to/results in/causes Y" - and repackage them as an applied,
# "suppose this situation happened" question rather than a straight
# definition lookup. This is still fully rule-based pattern matching (no
# reasoning is actually performed), but it gives a genuinely different
# question *style* that asks the student to apply a concept to a situation
# rather than just recite a definition, which is what "scenario question"
# means in a rule-based, non-ML system: a template applied to a
# cause/effect sentence the text already contains.
_SCENARIO_IF_RE = re.compile(
    r"^If\s+(?P<condition>.{5,150}?),\s+(?P<effect>.{5,200})$", re.IGNORECASE
)
_SCENARIO_CAUSAL_RE = re.compile(
    r"(?P<condition>[A-Z][A-Za-z0-9 ,\-]{5,120}?)\s+"
    r"(?:leads to|lead to|results in|result in|can cause|causes|may result in|often leads to)\s+"
    r"(?P<effect>[A-Za-z][^.]{5,200})",
    re.IGNORECASE,
)

# --- List / enumeration questions (new question type) ---------------------
# Targets sentences that introduce an enumerated list - "The four stages
# are: designing, launching, financing, and operating" or "Types of joins
# include INNER, LEFT, and RIGHT" - and asks the student to name the items.
# The extracted answer is itself a comma-separated list, which the fuzzy
# grader (fuzzy_grader.multi_item_recall) already knows how to grade
# per-item rather than as one all-or-nothing blob.
_LIST_RE = re.compile(
    r"^(?P<lead>[A-Z][A-Za-z0-9 \-]{3,90}?)\s+"
    r"(?:are|include|includes|comprise|comprises|consists? of)\s*:?\s*"
    r"(?P<items>[A-Za-z][^.]{10,250}?)\.?$",
    re.IGNORECASE,
)

# --- Comparison questions (new question type) ------------------------------
# Targets explicit comparative sentences - "TCP is more reliable than UDP",
# "SSDs are faster than hard drives" - and asks the student to state the
# comparison, rather than just define either term in isolation.
_COMPARISON_RE = re.compile(
    r"(?P<a>[A-Z][A-Za-z0-9\-]*(?:\s+[A-Za-z0-9\-]+){0,3})\s+(?:is|are)\s+"
    r"(?P<comparator>more\s+\w+|less\s+\w+|faster|slower|larger|smaller|bigger|"
    r"cheaper|safer|better|worse|heavier|lighter)\s+than\s+"
    r"(?P<b>[A-Za-z][A-Za-z0-9\-]*(?:\s+[A-Za-z0-9\-]+){0,3})",
    re.IGNORECASE,
)

# Words that signal the regex has drifted into a subordinate clause or a
# pronoun rather than a genuine subject noun phrase. Any candidate whose
# "term"/"concept" capture contains one of these is discarded outright,
# regardless of word count - this is what actually stops matches like
# "Organizations also scan when they" from ever reaching a question.
_NON_SUBJECT_WORDS = {
    "when", "while", "if", "because", "since", "unless", "before", "after",
    "although", "though", "who", "which", "that", "they", "he", "she", "it",
    "we", "you", "also", "thus", "therefore", "hence", "so", "and", "but",
    "where", "whereas",
}


def _is_valid_subject_phrase(term: str) -> bool:
    words = [w.lower().strip(".,") for w in term.split()]
    if not words:
        return False
    if any(w in _NON_SUBJECT_WORDS for w in words):
        return False
    # A genuine subject phrase shouldn't end on a verb-ish/pronoun word.
    if words[-1] in {"they", "it", "he", "she", "we", "you", "who"}:
        return False
    return True


# The non-greedy condition capture in _SCENARIO_CAUSAL_RE can sweep up a
# trailing filler adverb right before the trigger phrase (e.g. "...policies
# often lead to..." captures "policies often" as the condition). Strip
# these off so the generated scenario question reads naturally.
_TRAILING_FILLER_WORDS = {"often", "usually", "typically", "frequently", "sometimes", "generally", "commonly"}


def _strip_trailing_filler(phrase: str) -> str:
    words = phrase.split()
    while words and words[-1].lower().strip(",.") in _TRAILING_FILLER_WORDS:
        words = words[:-1]
    return " ".join(words)


_FACT_RE = re.compile(
    r".*\b(?:\d{1,4}|one|two|three|four|five|six|seven|eight|nine|ten)\b.*"
)

_NAMED_ENTITY_HINT_RE = re.compile(r"\b[A-Z]{2,}\b")

# Matches a single number/date/count token to blank out for a genuine
# fill-in-the-blank recall question, instead of clumsily appending "___?"
# to the end of the (sometimes long) source sentence.
_BLANKABLE_TOKEN_RE = re.compile(
    r"\b(\d{1,4}(?:st|nd|rd|th)?|one|two|three|four|five|six|seven|eight|nine|ten)\b",
    re.IGNORECASE,
)


# A number that is really a list marker ("2) Gives detailed information", "(3)", "4.") is not a
# fact worth testing. Blanking it produced questions like "Fill in the blank: _____) Gives ...".
_LIST_MARKER_RE = re.compile(r"(?:(?<=\s)|^|(?<=\())\d{1,2}\s?[\).\]](?=\s|$)")


def _is_list_marker(sentence, match):
    """True when the matched number is a list marker: followed by ')' / ']' / '.' + space, or
    wrapped in parentheses such as '(3)'."""
    tail = sentence[match.end():match.end() + 2]
    head = sentence[max(0, match.start() - 1):match.start()]
    if tail[:1] in {")", "]"}:
        return True
    if tail[:1] == "." and (len(tail) < 2 or tail[1:2] == " ") and match.group(0).isdigit():
        # "4. Is cheap" is a marker, but "in 2019." ends a sentence: only treat as a marker when
        # the number is short and starts the sentence or follows another marker.
        return len(match.group(0)) <= 2 and (match.start() == 0 or sentence[:match.start()].strip() == "")
    return head == "("


def _pick_blankable_token(sentence):
    """First number/count token that is a real fact. Sentences that contain several list markers
    are merged list fragments, so they get no blank question at all."""
    if len(re.findall(r"(?:^|\s)\d{1,2}\)", sentence)) >= 1:
        return None
    for match in _BLANKABLE_TOKEN_RE.finditer(sentence):
        if _is_list_marker(sentence, match):
            continue
        return match
    return None


def _split_sentences(text: str):
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return []
    # PDF text extraction (pdfplumber/pypdf) frequently drops the space
    # after a sentence-ending period when the source PDF used tight
    # justified columns, e.g. "...four stages.A business opportunity...".
    # Left unfixed, the sentence splitter below treats this as one giant
    # sentence and produces a garbled, merged question. Inserting a space
    # whenever a sentence-ending punctuation mark is immediately followed
    # by a capital letter recovers the intended sentence boundary.
    text = re.sub(r"([.!?])(?=[A-Z])", r"\1 ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return []
    raw = _SENTENCE_SPLIT_RE.split(text)
    # A hard cap on sentence length: anything this long is almost always a
    # mis-split/merged fragment rather than a single clean sentence, and is
    # not worth scoring at all (previously this was only *discouraged* via
    # the fuzzy quality score, which still let some garbled long sentences
    # through).
    return [s.strip() for s in raw if 8 < len(s.strip()) <= 280]


def _make_candidate(sentence, qtype, question_text, answer, position_ratio):
    return {
        "sentence": sentence,
        "question_type": qtype,
        "question_text": question_text.strip(),
        "correct_answer": answer.strip().rstrip(".") ,
        "position_ratio": position_ratio,
    }


_SUBJECT_LEAD_RE = re.compile(
    r"^([A-Z][A-Za-z0-9\-]*(?:\s+[A-Za-z0-9\-]+){0,3})\s+"
    r"(?:is|are|was|were|refers to|means|involves|requires)\b"
)


def _infer_subject_from_previous(previous_sentence):
    """Simple pronoun resolution: when a sentence's subject is a bare
    pronoun ("It is used to..."), notes are almost always still talking
    about whatever the previous sentence's subject was. Rather than
    discard a perfectly good explanation just because of the pronoun, pull
    the previous sentence's own subject noun phrase (the words before its
    first is/are/was/were/etc.) and substitute it in. This is a plain
    string-matching heuristic, not coreference resolution - it doesn't
    always get the right antecedent, which is why it's only used as a
    fallback when the direct match would otherwise be discarded outright."""
    if not previous_sentence:
        return None
    m = _SUBJECT_LEAD_RE.match(previous_sentence.strip())
    if not m:
        return None
    subject = m.group(1).strip()
    if _is_valid_subject_phrase(subject) and len(subject.split()) <= 4:
        return subject
    return None


def _extract_candidates(sentence: str, position_ratio: float, previous_sentence: str = None):
    candidates = []

    m = _ACRONYM_RE.search(sentence)
    if m:
        acronym = m.group("acronym").upper()
        expansion = m.group("expansion").strip().rstrip(".")
        cand = _make_candidate(
            sentence, "definition", f"What does {acronym} stand for?", expansion, position_ratio
        )
        cand["_acronym_pattern"] = True
        candidates.append(cand)

    m = _DEFINITION_RE.match(sentence)
    if m:
        term = m.group("term").strip()
        definition = m.group("definition").strip().rstrip(".")
        is_bare_pronoun = term.lower() in ("it", "this", "that", "these", "those", "there", "here")
        # "It is used to..." / "This is caused by..." are explanation-shaped
        # content, not a definition, even though _DEFINITION_RE's catch-all
        # second alternative technically matches them - leave those for the
        # _EXPLANATION_RE branch below instead of producing a misleading
        # "What is X?" question with an explanation as its answer.
        is_explanation_shaped = definition.lower().startswith(("used to", "used for", "caused by", "used in", "used when"))
        is_comparison_shaped = bool(_COMPARISON_RE.search(sentence))
        if is_bare_pronoun and not is_explanation_shaped:
            # Instead of discarding, try to resolve the pronoun using the
            # previous sentence's own subject before giving up on it.
            resolved = _infer_subject_from_previous(previous_sentence)
            if resolved:
                term = resolved
                is_bare_pronoun = False
        if (not is_explanation_shaped
                and not is_comparison_shaped
                and len(term.split()) <= 4
                and _is_valid_subject_phrase(term)
                and not is_bare_pronoun
                and not term.lower().startswith(("it ", "this ", "that ", "these ", "those ", "there ", "here "))):
            display_term = term
            words = term.split()
            # "An entrepreneur" reads more naturally as "an entrepreneur" in
            # the middle of a question; only the true sentence-start needs a
            # capital, and the question already opens with "What is".
            if len(words) > 1 and words[0].lower() in ("a", "an", "the"):
                display_term = words[0].lower() + " " + " ".join(words[1:])
            candidates.append(_make_candidate(
                sentence, "definition", f"What is {display_term}?", definition, position_ratio
            ))

    m = _EXPLANATION_RE.search(sentence)
    if m:
        concept = m.group("concept").strip()
        reason = m.group("reason").strip().rstrip(".")
        is_bare_pronoun = concept.lower() in ("it", "this", "that", "these", "those")
        if is_bare_pronoun:
            resolved = _infer_subject_from_previous(previous_sentence)
            if resolved:
                concept = resolved
                is_bare_pronoun = False
        if not is_bare_pronoun and _is_valid_subject_phrase(concept):
            candidates.append(_make_candidate(
                sentence, "explanation", f"Why is {concept.lower()} used?" if "used" in sentence.lower()
                else f"What causes {concept.lower()}?", reason, position_ratio
            ))

    # List/enumeration questions (new type): "The four stages are: X, Y, Z."
    m = _LIST_RE.match(sentence)
    if m:
        lead = m.group("lead").strip()
        items = m.group("items").strip().rstrip(".")
        if is_list_style_answer(items) and _is_valid_subject_phrase(lead) and len(lead.split()) <= 12:
            words = lead.split()
            display_lead = (words[0].lower() + " " + " ".join(words[1:])) if words[0].lower() in ("a", "an", "the") else lead
            candidates.append(_make_candidate(
                sentence, "list", f"What are {display_lead}?", items, position_ratio
            ))

    # Comparison questions (new type): "TCP is more reliable than UDP."
    m = _COMPARISON_RE.search(sentence)
    if m:
        a_term = m.group("a").strip()
        comparator = m.group("comparator").strip().lower()
        b_term = m.group("b").strip().rstrip(".")
        if _is_valid_subject_phrase(a_term) and len(b_term.split()) <= 6:
            candidates.append(_make_candidate(
                sentence, "comparison", f"How does {a_term} compare to {b_term}?",
                f"{a_term} is {comparator} than {b_term}", position_ratio
            ))

    # Scenario questions: prefer the "If X, Y" form when present (it's an
    # explicit conditional), otherwise fall back to the causal-verb form.
    scenario_added = False
    m = _SCENARIO_IF_RE.match(sentence)
    if m:
        condition = m.group("condition").strip().rstrip(".")
        effect = m.group("effect").strip().rstrip(".")
        if 3 <= len(condition.split()) <= 25 and 2 <= len(effect.split()) <= 30:
            candidates.append(_make_candidate(
                sentence, "scenario",
                f"Scenario: Suppose {condition[0].lower() + condition[1:] if condition else condition}. "
                f"What would you expect to happen?",
                effect, position_ratio
            ))
            scenario_added = True

    if not scenario_added:
        m = _SCENARIO_CAUSAL_RE.search(sentence)
        if m:
            condition = _strip_trailing_filler(m.group("condition").strip().rstrip(".").rstrip(","))
            effect = m.group("effect").strip().rstrip(".")
            if (condition and _is_valid_subject_phrase(condition)
                    and 2 <= len(condition.split()) <= 20 and 2 <= len(effect.split()) <= 30):
                lowered_condition = condition[0].lower() + condition[1:]
                candidates.append(_make_candidate(
                    sentence, "scenario",
                    f"Scenario: In a situation involving {lowered_condition}, what is the likely result?",
                    effect, position_ratio
                ))

    if _FACT_RE.match(sentence) and 6 <= len(sentence.split()) <= 32:
        # Build a genuine fill-in-the-blank recall question by blanking out
        # the first number/count token in the sentence, rather than
        # clumsily appending "___?" after a (sometimes long) verbatim
        # sentence. This produces a short, natural question and a short,
        # checkable correct answer (just the blanked word) instead of the
        # entire source sentence as the "answer".
        blank_match = _pick_blankable_token(sentence)
        if blank_match:
            blanked_sentence = (
                sentence[:blank_match.start()] + "_____" + sentence[blank_match.end():]
            ).rstrip(".")
            candidates.append(_make_candidate(
                sentence, "recall", f"Fill in the blank: {blanked_sentence}",
                blank_match.group(0), position_ratio
            ))

    return candidates


# ---------------------------------------------------------------------------
# Stage 2: fuzzy quality scoring
# ---------------------------------------------------------------------------

def _length_membership(word_count):
    return {
        "too_short": trapezoidal(word_count, 0, 0, 4, 8),
        "ideal": triangular(word_count, 5, 12, 24),
        "too_long": trapezoidal(word_count, 20, 30, 60, 61),
    }


def _keyword_density_membership(density):
    return {
        "low": trapezoidal(density, 0, 0, 0.05, 0.15),
        "medium": triangular(density, 0.08, 0.18, 0.32),
        "high": trapezoidal(density, 0.25, 0.4, 1.0, 1.01),
    }


def _position_membership(ratio):
    return {
        "early": trapezoidal(ratio, 0, 0, 0.15, 0.4),
        "mid": triangular(ratio, 0.2, 0.5, 0.8),
        "late": trapezoidal(ratio, 0.6, 0.85, 1.0, 1.01),
    }


_QUALITY_OUTPUT = {"discard": 5, "low": 30, "medium": 55, "high": 78, "excellent": 95}


def score_candidate_quality(candidate: dict, bold_terms: set = None) -> float:
    # Acronym-expansion matches are a highly reliable rule match regardless
    # of sentence length (they are often short by nature, e.g. "TCP stands
    # for..."), so they bypass the length-based fuzzy scoring and receive a
    # fixed high-confidence quality score instead of being unfairly
    # penalised for brevity.
    if candidate.get("_acronym_pattern"):
        return 0.88

    words = candidate["sentence"].split()
    word_count = len(words)
    content_tokens = tokenize(candidate["sentence"])
    density = (len(set(content_tokens)) / word_count) if word_count else 0

    length_m = _length_membership(word_count)
    density_m = _keyword_density_membership(density)
    position_m = _position_membership(candidate["position_ratio"])

    activations = []
    # Ideal length + decent keyword density -> high/excellent quality.
    activations.append((_QUALITY_OUTPUT["excellent"], min(length_m["ideal"], density_m["high"])))
    activations.append((_QUALITY_OUTPUT["high"], min(length_m["ideal"], density_m["medium"])))
    activations.append((_QUALITY_OUTPUT["high"], min(length_m["ideal"], position_m["early"])))
    activations.append((_QUALITY_OUTPUT["medium"], min(length_m["ideal"], density_m["low"])))
    activations.append((_QUALITY_OUTPUT["medium"], min(length_m["too_long"], density_m["high"])))
    activations.append((_QUALITY_OUTPUT["low"], length_m["too_long"]))
    activations.append((_QUALITY_OUTPUT["low"], min(length_m["too_short"], density_m["medium"])))
    activations.append((_QUALITY_OUTPUT["discard"], length_m["too_short"]))

    crisp = centroid_defuzzify(activations, domain_min=0, domain_max=100, steps=101)
    score = crisp / 100.0

    # Structural boost: a sentence whose defined term was actually bolded
    # in the source PDF is a genuinely stronger signal than anything text
    # analysis alone can offer - notes almost always bold the exact term
    # being defined. This nudges (not overrides) the fuzzy score upward
    # rather than replacing it outright.
    if bold_terms:
        term_field = (candidate.get("question_text") or "") + " " + candidate["sentence"]
        term_words = {w.strip(".,:;?") for w in term_field.split()}
        if term_words & {t.lower() for t in bold_terms} or any(
            bt.lower() in term_field.lower() for bt in bold_terms if len(bt) > 3
        ):
            score = min(1.0, score + 0.08)

    return round(score, 3)


# ---------------------------------------------------------------------------
# Stage 3: fuzzy de-duplication
# ---------------------------------------------------------------------------

def _fingerprint(question_text: str) -> str:
    tokens = sorted(set(tokenize(question_text)))
    return hashlib.sha256(" ".join(tokens).encode("utf-8")).hexdigest()


def is_near_duplicate(question_text: str, existing_texts, threshold=0.82) -> bool:
    for existing in existing_texts:
        if levenshtein_ratio(question_text, existing) >= threshold:
            return True
    return False


def _dedup_key(question_text: str, correct_answer: str) -> str:
    # Combine question + answer for deduplication so that two questions
    # sharing the same template (e.g. "What is X?") are not falsely flagged
    # as duplicates of each other just because the template/wording is
    # similar - the correct answer carries the distinguishing content that
    # tells "What is Entrepreneurship?" apart from "What is An entrepreneur?".
    return f"{question_text} || {correct_answer}"



# ---------------------------------------------------------------------------
# Stage 4: source-grounded question judging
# ---------------------------------------------------------------------------

_STOP_Q = {"what", "which", "how", "why", "where", "when", "who", "does", "do", "did", "is", "are", "was", "were", "can", "could", "would", "should", "the", "a", "an", "of", "to", "in", "for", "from", "according", "following"}
_AMBIGUOUS_PATTERNS = (
    r"\bwhat is the main reason\b", r"\bwhy is .* important\b", r"\bwhat is the best\b",
    r"\bwhat is the most\b", r"\bwhat would you do\b", r"\bwhich is better\b",
)

def _content_stems(text):
    return set(stem_tokens(tokenize(text)))


def _source_support_score(question, answer, source):
    src = _content_stems(source)
    q = _content_stems(question)
    a = _content_stems(answer)
    if not src or not a:
        return 0.0
    answer_overlap = len(a & src) / max(1, len(a))
    question_overlap = len(q & src) / max(1, len(q))
    # Answers should be substantially grounded; question overlap is a useful
    # secondary signal but must not dominate short answers such as "TCP".
    return round(min(1.0, 0.72 * answer_overlap + 0.28 * question_overlap), 3)


def _answerability_score(question, answer, source):
    q = question.lower().strip()
    a = answer.strip().lower()
    if len(a) < 1 or len(q) < 8:
        return 0.0
    if "_____" in q and a in q.replace("_____", ""):
        return 0.95
    # A direct definition/explanation answer should be represented by content
    # from the source, not invented outside vocabulary.
    support = _source_support_score(question, answer, source)
    return round(min(1.0, support + (0.10 if len(a.split()) <= 25 else 0.0)), 3)


def _clarity_score(question, answer):
    words = question.split()
    score = 1.0
    if len(words) < 4:
        score -= 0.35
    if len(words) > 35:
        score -= 0.20
    if question.count("?") != 1 and not question.lower().startswith("fill in the blank") and not question.lower().startswith("scenario:"):
        score -= 0.15
    if answer.endswith("?"):
        score -= 0.20
    return round(max(0.0, min(1.0, score)), 3)


def _ambiguity_score(question, answer, source):
    q = question.lower()
    penalty = 0.0
    for pattern in _AMBIGUOUS_PATTERNS:
        if re.search(pattern, q):
            penalty += 0.18
    # If the answer is very short but the source contains several competing
    # candidates, the rule-based engine cannot safely prove uniqueness.
    if len(answer.split()) <= 3:
        answer_stem = _content_stems(answer)
        src_sentences = _split_sentences(source)
        competing = 0
        for sent in src_sentences:
            if answer_stem and answer_stem <= _content_stems(sent):
                competing += 1
        if competing > 3:
            penalty += 0.12
    return round(max(0.0, 1.0 - penalty), 3)


def _bloom_level(question_type, question_text):
    q = question_text.lower()
    if question_type == "scenario" or any(x in q for x in ("apply", "calculate", "given that", "suppose")):
        return "Apply"
    if question_type == "comparison" or any(x in q for x in ("compare", "differentiate", "distinguish")):
        return "Analyze"
    if question_type == "list":
        return "Remember"
    if question_type == "explanation" or any(x in q for x in ("why", "explain")):
        return "Understand"
    return "Remember"


def _validate_mc_options(correct_answer, options, source):
    if not isinstance(options, list) or len(options) not in {3, 4}:
        return 0.0, ["MCQ must contain three or four options."]
    normalized = [str(o).strip().lower() for o in options]
    if len(set(normalized)) != len(normalized):
        return 0.0, ["MCQ options must be unique."]
    correct = correct_answer.strip().lower()
    if correct not in normalized:
        return 0.0, ["Correct answer is missing from the option set."]
    support = [_source_support_score("", o, source) for o in options]
    # A distractor that is strongly supported by the same source may also be
    # correct, so reject it when it has similar support to the intended answer.
    correct_support = support[normalized.index(correct)]
    issues = []
    for i, val in enumerate(support):
        if i != normalized.index(correct) and val >= max(0.78, correct_support - 0.03):
            issues.append("A distractor appears strongly supported by the source.")
            break
    return (0.95 if not issues else 0.55), issues


def judge_candidate(candidate, source_text):
    """Return a deterministic quality gate for a generated question.

    The judge intentionally never invents facts. It can only reward evidence
    that exists in the supplied source and rejects structural/grounding
    failures. This makes generation auditable and safe for automated banks.
    """
    question = candidate.get("question_text", "")
    answer = candidate.get("correct_answer", "")
    source = candidate.get("sentence") or source_text or ""
    grounding = _source_support_score(question, answer, source)
    answerability = _answerability_score(question, answer, source)
    clarity = _clarity_score(question, answer)
    ambiguity = _ambiguity_score(question, answer, source)
    mc_score, mc_issues = _validate_mc_options(answer, candidate.get("options"), source) if candidate.get("question_type") == "multiple_choice" else (1.0, [])
    bloom = _bloom_level(candidate.get("question_type", ""), question)
    overall = round(0.35 * grounding + 0.30 * answerability + 0.15 * clarity + 0.10 * ambiguity + 0.10 * mc_score, 3)
    reasons = list(mc_issues)
    if grounding < 0.45:
        reasons.append("Answer is weakly grounded in the source passage.")
    if answerability < 0.50:
        reasons.append("The source does not provide strong enough evidence for the answer.")
    if clarity < 0.65:
        reasons.append("Question wording is unclear or structurally weak.")
    if ambiguity < 0.65:
        reasons.append("Question may admit multiple interpretations.")
    return {
        "passed": overall >= 0.70 and grounding >= 0.50 and answerability >= 0.50 and not mc_issues,
        "overall_score": overall,
        "source_support": grounding,
        "answerability": answerability,
        "clarity": clarity,
        "ambiguity": ambiguity,
        "bloom_level": bloom,
        "issues": reasons,
    }

# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

QUALITY_THRESHOLD = 0.45


def generate_table_questions(tables, max_questions_per_table=8):
    """
    Turns extracted PDF tables (list of row-lists, first row treated as
    header) directly into recall questions: for every data row, ask "What
    is the <column header> for <row label>?" with the cell value as the
    answer. A table row is essentially a pre-packaged fact, so this needs
    no sentence-pattern matching at all - it is the most reliable question
    source available when the source notes actually contain a table.
    """
    questions = []
    for table in tables:
        if not table or len(table) < 2:
            continue
        header = [str(c).strip() if c else "" for c in table[0]]
        if len(header) < 2 or not any(header):
            continue
        row_label_col = 0
        count_for_table = 0
        for row in table[1:]:
            if count_for_table >= max_questions_per_table:
                break
            if not row or len(row) < 2:
                continue
            row_label = str(row[row_label_col] or "").strip()
            if not row_label or len(row_label) > 60:
                continue
            for col_idx in range(1, len(row)):
                if col_idx >= len(header) or not header[col_idx]:
                    continue
                cell_value = str(row[col_idx] or "").strip()
                if not cell_value or len(cell_value) > 150:
                    continue
                question_text = f"What is the {header[col_idx]} for {row_label}?"
                source_row = " | ".join([str(v or "").strip() for v in row[:len(header)]])
                source_excerpt = " | ".join([str(header[col_idx]).strip(), row_label, cell_value])
                questions.append({
                    "question_text": question_text,
                    "question_type": "table",
                    "correct_answer": cell_value,
                    "quality_score": 0.8,  # tables are a reliable structural source
                    "source_hash": _fingerprint(question_text),
                    "source_excerpt": source_excerpt,
                    "sentence": source_row,
                })
                count_for_table += 1
                if count_for_table >= max_questions_per_table:
                    break
    return questions


def _add_multiple_choice_variants(accepted, max_variants=40):
    """Create rule-based MC variants from other extracted answers.

    No model is used: distractors are simply other correct answers from the
    same generated pool, making the transformation deterministic and
    explainable.
    """
    eligible = [q for q in accepted if q["question_type"] in {"definition", "recall", "fact"} and len(q["correct_answer"].strip()) > 1]
    answers = []
    for q in eligible:
        ans = q["correct_answer"].strip()
        if ans not in answers:
            answers.append(ans)
    variants = []
    for idx, base in enumerate(eligible):
        if len(answers) < 3 or len(variants) >= max_variants:
            break
        correct = base["correct_answer"].strip()
        distractors = [a for a in answers if a != correct]
        seed = int(hashlib.sha256(base["question_text"].encode("utf-8")).hexdigest()[:12], 16)
        rng = __import__("random").Random(seed)
        rng.shuffle(distractors)
        option_count = 4 if len(distractors) >= 3 else 3
        options = distractors[:option_count - 1] + [correct]
        rng.shuffle(options)
        mc_candidate = {
            "question_text": base["question_text"], "question_type": "multiple_choice",
            "correct_answer": correct, "options": options, "sentence": base.get("sentence") or base.get("source_excerpt") or correct,
        }
        judgment = judge_candidate(mc_candidate, mc_candidate["sentence"])
        if not judgment["passed"]:
            continue
        variants.append({
            "question_text": base["question_text"],
            "question_type": "multiple_choice",
            "correct_answer": correct,
            "options": options,
            "difficulty_level": _question_difficulty(base["question_type"]),
            "quality_score": min(base["quality_score"], judgment["overall_score"]),
            "source_hash": _fingerprint(base["question_text"] + "::mc"),
            "validation": judgment,
            "source_excerpt": base.get("sentence", "")[:1000],
        })
    return variants


def _question_difficulty(question_type):
    if question_type in {"definition", "recall"}:
        return "Easy"
    if question_type in {"scenario", "comparison"}:
        return "Hard"
    return "Medium"


def generate_questions(text: str, existing_question_texts=None, max_questions=200,
                        bold_terms: set = None, tables: list = None):
    """
    Returns a list of dicts: {question_text, question_type, correct_answer,
    quality_score, source_hash}, ranked by descending quality and already
    deduplicated fuzzily both internally and against existing_question_texts.

    existing_question_texts may be either a list of plain question strings
    (legacy) or a list of "question || answer" dedup keys as produced by
    _dedup_key - both are accepted since a bare question string is still a
    valid (if less precise) point of comparison.

    bold_terms/tables are optional structural signals extracted from the
    source PDF (see pdf_service.extract_structure) - bold_terms nudges the
    fuzzy quality score for sentences defining a term the PDF itself
    emphasised, and tables produces additional high-reliability questions
    directly from any tabular data in the notes.
    """
    existing_question_texts = list(existing_question_texts or [])
    sentences = _split_sentences(text)
    total = max(len(sentences), 1)

    all_candidates = []
    for idx, sentence in enumerate(sentences):
        position_ratio = idx / total
        previous_sentence = sentences[idx - 1] if idx > 0 else None
        for cand in _extract_candidates(sentence, position_ratio, previous_sentence):
            cand["quality_score"] = score_candidate_quality(cand, bold_terms=bold_terms)
            all_candidates.append(cand)

    # Table-derived questions are pre-scored (0.8, a reliable structural
    # source) and already shaped like the final accepted-question dicts,
    # so they're merged in before ranking rather than needing a second
    # accept/dedup pass of their own.
    if tables:
        for tq in generate_table_questions(tables):
            all_candidates.append({
                "sentence": tq.get("sentence") or tq.get("source_excerpt") or tq["question_text"],
                "source_excerpt": tq.get("source_excerpt") or tq.get("sentence") or tq["question_text"],
                "question_type": tq["question_type"],
                "question_text": tq["question_text"],
                "correct_answer": tq["correct_answer"],
                "quality_score": tq["quality_score"],
            })

    # Rank best-first so that when we deduplicate, we keep the
    # highest-quality phrasing of any repeated concept.
    all_candidates.sort(key=lambda c: c["quality_score"], reverse=True)

    accepted = []
    seen_keys = list(existing_question_texts)
    for cand in all_candidates:
        if cand["quality_score"] < QUALITY_THRESHOLD:
            continue
        judgment = judge_candidate(cand, cand.get("sentence", ""))
        if not judgment["passed"]:
            continue
        cand["validation"] = judgment
        cand["quality_score"] = round(min(cand["quality_score"], judgment["overall_score"]), 3)
        key = _dedup_key(cand["question_text"], cand["correct_answer"])
        if is_near_duplicate(key, seen_keys):
            continue
        seen_keys.append(key)
        accepted.append({
            "question_text": cand["question_text"],
            "question_type": cand["question_type"],
            "correct_answer": cand["correct_answer"],
            "options": None,
            "difficulty_level": _question_difficulty(cand["question_type"]),
            "quality_score": cand["quality_score"],
            "source_hash": _fingerprint(cand["question_text"]),
            "validation": cand.get("validation", {}),
            "source_excerpt": cand.get("sentence", "")[:1000],
            "sentence": cand.get("sentence", ""),
        })
        if len(accepted) >= max_questions:
            break

    # Add a second, explicitly multiple-choice representation for eligible
    # definition/recall questions. This is an augmentation, not a replacement
    # for the existing free-text question formats.
    mc_variants = _add_multiple_choice_variants(accepted, max_variants=min(40, max_questions))
    for mc in mc_variants:
        mc_key = _dedup_key(mc["question_text"], mc["correct_answer"]) + " || multiple_choice"
        if any(q.get("question_type") == "multiple_choice" and _dedup_key(q["question_text"], q["correct_answer"]) + " || multiple_choice" == mc_key for q in accepted):
            continue
        accepted.append(mc)

    return accepted[:max_questions + len(mc_variants)]

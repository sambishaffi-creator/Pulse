"""
Lightweight, dependency-free text similarity utilities.

These are classical string-matching algorithms (edit distance, token set
overlap), not machine learning: there is no training and no learned
parameters, only well-known deterministic formulas. They are the numeric
building blocks fed into the fuzzy grading and fuzzy question-quality
systems (see fuzzy_grader.py and question_engine.py).
"""
import re
from difflib import SequenceMatcher

_STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "of", "in", "on", "to",
    "and", "or", "it", "its", "this", "that", "these", "those", "as", "by",
    "for", "with", "at", "from", "be", "been", "being", "has", "have", "had",
}

# A small, hand-authored synonym map covering common computing/academic
# terms. This lets the fuzzy grader recognise that "quick" ~= "fast" or
# "mistake" ~= "error" without needing any ML model. It is intentionally
# small and transparent - a real deployment could extend it per-unit.
_SYNONYM_GROUPS = [
    # general academic wording
    {"fast", "quick", "rapid", "speedy"}, {"error", "mistake", "fault", "flaw"}, {"big", "large", "huge"},
    {"small", "tiny", "little"}, {"duplicate", "redundant", "repeated", "copy"}, {"redundancy", "duplication", "repetition"},
    {"process", "procedure", "method", "technique"}, {"store", "save", "persist", "retain", "keep"},
    {"retrieve", "fetch", "get", "obtain", "access"}, {"structure", "arrangement", "organisation", "organization"},
    {"organise", "organize", "arrange"}, {"show", "display", "present", "exhibit"}, {"use", "utilise", "utilize", "employ"},
    {"help", "assist", "support", "aid"}, {"begin", "start", "initiate", "commence"}, {"end", "finish", "terminate", "complete"},
    {"make", "create", "produce", "generate", "build"}, {"change", "modify", "alter", "update", "amend"},
    {"remove", "delete", "erase", "eliminate"}, {"check", "verify", "validate", "confirm"}, {"need", "require"},
    {"important", "essential", "vital", "crucial", "key"}, {"main", "primary", "principal", "chief"},
    {"part", "component", "element", "section", "portion"}, {"goal", "aim", "objective", "purpose", "target"},
    {"result", "outcome", "output", "consequence"}, {"cause", "reason", "source"}, {"benefit", "advantage", "merit"},
    {"drawback", "disadvantage", "limitation", "weakness"}, {"increase", "grow", "rise", "expand"},
    {"decrease", "reduce", "shrink", "decline", "lower"}, {"example", "instance", "illustration"},
    {"describe", "explain", "outline", "define"}, {"group", "set", "collection", "cluster"},
    {"rule", "regulation", "policy", "principle"}, {"fix", "repair", "correct", "resolve"},
    {"manage", "control", "administer", "oversee"}, {"plan", "design", "scheme", "blueprint"},
    {"test", "examine", "assess", "evaluate"}, {"link", "connection", "relationship", "association"},
    {"unique", "distinct", "individual", "one-of-a-kind"}, {"whole", "entire", "complete", "full"},
    {"often", "frequently", "commonly", "regularly"}, {"quickly", "rapidly", "swiftly"},
    {"smart", "intelligent", "clever"}, {"cheap", "inexpensive", "affordable", "low-cost"},
    {"safe", "secure", "protected"}, {"danger", "risk", "hazard", "threat"},
    # computing / information systems vocabulary
    {"database", "databank", "data-store"}, {"table", "relation", "entity"}, {"row", "record", "tuple"},
    {"column", "field", "attribute"}, {"program", "software", "application", "app"}, {"computer", "machine", "pc"},
    {"network", "net", "web"}, {"user", "client", "end-user", "customer"}, {"server", "host"},
    {"code", "source", "script"}, {"bug", "defect", "glitch"}, {"memory", "storage", "ram"},
    {"password", "passcode", "credential"}, {"encrypt", "encode", "cipher", "scramble"},
    {"requirement", "specification", "need"}, {"stakeholder", "interested-party"}, {"model", "representation", "abstraction"},
    {"diagram", "chart", "figure", "graph"}, {"interface", "ui", "front-end"}, {"login", "sign-in", "logon", "authenticate"},
    {"backup", "copy", "archive"}, {"query", "request", "search"}, {"integrity", "consistency", "accuracy"},
    {"constraint", "restriction", "limitation"}, {"relationship", "association", "link"}, {"entity", "object", "thing"},
    # business / management vocabulary
    {"profit", "gain", "earnings", "surplus"}, {"loss", "deficit"}, {"customer", "client", "buyer", "consumer"},
    {"employee", "worker", "staff"}, {"manager", "supervisor", "head"}, {"market", "marketplace"}, {"cost", "expense", "price"},
    {"strategy", "approach", "tactic"}, {"company", "firm", "business", "organisation", "organization", "enterprise"},
    # sciences
    {"cell", "unit"}, {"energy", "power"}, {"heat", "thermal", "warmth"}, {"speed", "velocity", "pace"},
    {"force", "push", "pull"}, {"mass", "weight"}, {"matter", "substance", "material"}, {"organism", "creature", "being"},
]

SYNONYMS = {}
for _group in _SYNONYM_GROUPS:
    for _w in _group:
        SYNONYMS.setdefault(_w, set()).update(_group - {_w})
# "connection" also means a session in networking; keep the original asymmetric entry
SYNONYMS.setdefault("connection", set()).add("session")


# Lets the grader treat "four", "4", and "4th" as the same answer - this
# directly fixes a common false-negative in the fill-in-the-blank recall
# questions, where the source sentence might say "four stages" but a
# student naturally types the digit "4" (or vice versa).
_NUMBER_WORD_MAP = {
    "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
    "eleven": "11", "twelve": "12", "thirteen": "13", "fourteen": "14",
    "fifteen": "15", "sixteen": "16", "seventeen": "17", "eighteen": "18",
    "nineteen": "19", "twenty": "20",
    "first": "1", "second": "2", "third": "3", "fourth": "4", "fifth": "5",
    "sixth": "6", "seventh": "7", "eighth": "8", "ninth": "9", "tenth": "10",
}
_ORDINAL_SUFFIX_RE = re.compile(r"^(\d+)(st|nd|rd|th)$")


def _canonicalize_number_token(word: str) -> str:
    if word in _NUMBER_WORD_MAP:
        return _NUMBER_WORD_MAP[word]
    m = _ORDINAL_SUFFIX_RE.match(word)
    if m:
        return m.group(1)
    return word


def normalize(text: str) -> str:
    text = text.lower().strip()
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def tokenize(text: str, remove_stopwords=True):
    words = normalize(text).split()
    words = [_canonicalize_number_token(w) for w in words]
    if remove_stopwords:
        words = [w for w in words if w not in _STOPWORDS]
    return words


# ---------------------------------------------------------------------------
# Stemming: a compact implementation of the classic Porter Stemmer
# (Porter, 1980). This is NOT machine learning - it is a fixed sequence of
# suffix-stripping rules (identical in spirit to a big regex cascade) with
# no training data and no learned parameters, just like the rest of this
# codebase's rule-based approach. Stemming lets the grader recognise that
# "process", "processing", and "processed" are the same underlying word,
# which meaningfully improves token-overlap and keyword-recall accuracy for
# free-text answers that are correctly worded but in a different tense or
# form than the stored answer.
# ---------------------------------------------------------------------------
_VOWELS = set("aeiou")


def _is_consonant(word, i):
    ch = word[i]
    if ch in _VOWELS:
        return False
    if ch == "y":
        return i == 0 or not _is_consonant(word, i - 1)
    return True


def _measure(stem):
    """Counts VC repetitions (the Porter 'm' measure) in a stem."""
    form = "".join("C" if _is_consonant(stem, i) else "V" for i in range(len(stem)))
    return form.count("VC")


def _contains_vowel(stem):
    return any(not _is_consonant(stem, i) for i in range(len(stem)))


def _ends_double_consonant(word):
    return len(word) >= 2 and word[-1] == word[-2] and _is_consonant(word, len(word) - 1)


def _ends_cvc(word):
    if len(word) < 3:
        return False
    a, b, c = word[-3], word[-2], word[-1]
    if not (_is_consonant(word, len(word) - 3) and not _is_consonant(word, len(word) - 2)
            and _is_consonant(word, len(word) - 1)):
        return False
    return c not in ("w", "x", "y")


def porter_stem(word: str) -> str:
    word = word.lower()
    if len(word) <= 2 or not word.isalpha():
        return word

    # Step 1a: plurals / -sses / -ies
    if word.endswith("sses"):
        word = word[:-2]
    elif word.endswith("ies"):
        word = word[:-2]
    elif word.endswith("ss"):
        pass
    elif word.endswith("s") and len(word) > 1:
        word = word[:-1]

    # Step 1b: -eed / -ed / -ing
    if word.endswith("eed"):
        if _measure(word[:-3]) > 0:
            word = word[:-1]
    else:
        stripped = None
        if word.endswith("ed") and _contains_vowel(word[:-2]):
            stripped = word[:-2]
        elif word.endswith("ing") and _contains_vowel(word[:-3]):
            stripped = word[:-3]
        if stripped is not None:
            word = stripped
            if word.endswith(("at", "bl", "iz")):
                word += "e"
            elif _ends_double_consonant(word) and word[-1] not in ("l", "s", "z"):
                word = word[:-1]
            elif _measure(word) == 1 and _ends_cvc(word):
                word += "e"

    # Step 1c: y -> i
    if word.endswith("y") and len(word) > 1 and _contains_vowel(word[:-1]):
        word = word[:-1] + "i"

    # Step 2: common derivational suffixes (a representative subset of the
    # full Porter rule table - enough to cover the vocabulary typically
    # found in academic course notes, without the rarely-used tail rules).
    step2_suffixes = [
        ("ational", "ate"), ("tional", "tion"), ("ization", "ize"), ("ation", "ate"),
        ("ator", "ate"), ("alism", "al"), ("iveness", "ive"), ("fulness", "ful"),
        ("ousness", "ous"), ("aliti", "al"), ("iviti", "ive"), ("biliti", "ble"),
    ]
    for suffix, replacement in step2_suffixes:
        if word.endswith(suffix) and _measure(word[: -len(suffix)]) > 0:
            word = word[: -len(suffix)] + replacement
            break

    # Step 3: further common suffixes.
    step3_suffixes = [("icate", "ic"), ("ative", ""), ("alize", "al"), ("iciti", "ic"), ("ical", "ic"), ("ful", ""), ("ness", "")]
    for suffix, replacement in step3_suffixes:
        if word.endswith(suffix) and _measure(word[: -len(suffix)]) > 0:
            word = word[: -len(suffix)] + replacement
            break

    # Step 4: strip common Latinate suffixes when the remaining stem is
    # "substantial enough" (m > 1), the classic Porter guard against
    # over-stemming short words.
    step4_suffixes = [
        "al", "ance", "ence", "er", "ic", "able", "ible", "ant", "ement",
        "ment", "ent", "ion", "ou", "ism", "ate", "iti", "ous", "ive", "ize",
    ]
    for suffix in sorted(step4_suffixes, key=len, reverse=True):
        if word.endswith(suffix):
            stem = word[: -len(suffix)]
            if suffix == "ion" and not (stem.endswith("s") or stem.endswith("t")):
                continue
            if _measure(stem) > 1:
                word = stem
            break

    # Step 5a/5b: drop a trailing silent 'e' or a redundant double 'l'.
    if word.endswith("e"):
        stem = word[:-1]
        m = _measure(stem)
        if m > 1 or (m == 1 and not _ends_cvc(stem)):
            word = stem
    if word.endswith("ll") and _measure(word[:-1]) > 1:
        word = word[:-1]

    return word


def _drop_adverb_ending(word):
    """"uniquely" -> "unique": long words ending in -ely are adverbs of an adjective the notes use."""
    return word[:-2] if len(word) >= 7 and word.endswith("ely") else word


def stem_word(word):
    return porter_stem(_drop_adverb_ending(word)) if word.isalpha() else word


def stem_tokens(tokens):
    return [stem_word(t) for t in tokens]


# ---------------------------------------------------------------------------
# Negation detection
# ---------------------------------------------------------------------------
# A real accuracy gap in plain overlap/recall scoring: "normalisation
# reduces redundancy" and "normalisation increases redundancy" share almost
# every word, so a naive grader would score them as highly similar even
# though one is backwards. This counts negation markers in each string; if
# one has an odd number and the other doesn't (a double negative cancels
# itself out, so parity - not raw count - is what matters), the two
# statements are very likely making opposite claims.
_NEGATION_WORDS = {
    "not", "no", "never", "none", "without", "cannot", "isn't", "aren't",
    "wasn't", "weren't", "doesn't", "don't", "didn't", "won't", "can't",
    "shouldn't", "wouldn't", "couldn't", "hasn't", "haven't", "hadn't",
    "neither", "nor", "lack", "lacks", "lacking", "unable",
}


def negation_count(text: str) -> int:
    words = normalize(text).split()
    return sum(1 for w in words if w in _NEGATION_WORDS)


def has_negation_mismatch(a: str, b: str) -> bool:
    """True if the two texts disagree in negation parity - a strong signal
    that they make opposite claims even though their words otherwise
    overlap heavily."""
    return (negation_count(a) % 2) != (negation_count(b) % 2)


# Grammatical negation words ("not", "never") only catch one kind of
# "backwards answer". A student can just as easily flip the meaning with an
# antonym instead of a negation - "normalisation increases redundancy"
# instead of "reduces" is wrong in exactly the same way, with no negation
# word in sight. This is a small, hand-authored antonym dictionary keyed on
# word STEMS (so "increase"/"increases"/"increasing" all match one entry),
# checked independently of the negation-word check above. Each stem maps to
# a SET of antonym stems (not just one) since a word can have more than one
# common opposite ("reduce" is opposed by both "increase" and "raise").
# Like the SYNONYMS dictionary, this is deliberately small and transparent
# rather than an attempt at exhaustive antonym coverage.
_ANTONYM_STEM_PAIRS = {
    "increas": {"decreas", "reduc", "lower"},
    "decreas": {"increas", "rais"},
    "reduc": {"increas", "rais"},
    "rais": {"reduc", "decreas", "lower"},
    "lower": {"increas", "rais"},
    "rise": {"fall"}, "fall": {"rise"},
    "faster": {"slower"}, "slower": {"faster"},
    "more": {"less"}, "less": {"more"},
    "before": {"after"}, "after": {"before"},
    "true": {"false"}, "false": {"true"},
    "correct": {"incorrect"}, "incorrect": {"correct"},
    "allow": {"prevent"}, "prevent": {"allow"},
    "improv": {"worsen"}, "worsen": {"improv"},
    "strengthen": {"weaken"}, "weaken": {"strengthen"},
    "enabl": {"disabl"}, "disabl": {"enabl"},
    "abov": {"below"}, "below": {"abov"},
    "same": {"differ"}, "differ": {"same"},
    "success": {"fail"}, "fail": {"success"},
}


# Confusable and opposite word pairs worth catching in revision answers. Converted to stems when the module loads.
_ANTONYM_WORD_PAIRS = [
    ("unique", "duplicate"), ("allow", "disallow"), ("primary", "foreign"), ("mitosis", "meiosis"),
    ("synchronous", "asynchronous"), ("internal", "external"), ("static", "dynamic"), ("public", "private"),
    ("input", "output"), ("encrypt", "decrypt"), ("serial", "parallel"), ("centralised", "decentralised"),
    ("inheritance", "composition"), ("stack", "queue"), ("compile", "interpret"), ("horizontal", "vertical"),
    ("positive", "negative"), ("maximum", "minimum"), ("early", "late"), ("open", "closed"), ("simple", "complex"),
    ("supply", "demand"), ("asset", "liability"), ("inflation", "deflation"), ("qualitative", "quantitative"),
    ("independent", "dependent"), ("necessary", "sufficient"), ("single", "multiple"), ("cause", "effect"),
]
for _x, _y in _ANTONYM_WORD_PAIRS:
    _sx, _sy = porter_stem(_x), porter_stem(_y)
    _ANTONYM_STEM_PAIRS.setdefault(_sx, set()).add(_sy)
    _ANTONYM_STEM_PAIRS.setdefault(_sy, set()).add(_sx)


def has_antonym_conflict(a: str, b: str) -> bool:
    """True if text `a` contains the stemmed antonym of some word actually
    present in text `b` (or vice versa) - e.g. one answer says
    "increases" where the other says "reduces". Checked on stems so
    different tenses/forms of the same root word still match."""
    stems_a = set(stem_tokens(tokenize(a)))
    stems_b = set(stem_tokens(tokenize(b)))
    for word in stems_a:
        antonyms = _ANTONYM_STEM_PAIRS.get(word)
        # Conflict only when the reference has the opposite word AND the answer does not also use it:
        # an answer that mentions both "primary" and "foreign" is contrasting them, not contradicting.
        if antonyms and ((antonyms & stems_b) - stems_a):
            return True
    return False


# ---------------------------------------------------------------------------
# Multi-item ("list-style") answers
# ---------------------------------------------------------------------------
# Many extracted definitions are themselves lists, e.g. "designing,
# launching, and running a new business". A student who gets 2 of those 3
# items right currently gets graded as one all-or-nothing blob against the
# whole phrase. Splitting on commas/"and"/"or" and scoring each item's
# presence separately gives fairer partial credit for list-style answers.
_ITEM_SPLIT_RE = re.compile(r",|\band\b|\bor\b", re.IGNORECASE)


def split_into_items(text: str):
    parts = [p.strip(" .") for p in _ITEM_SPLIT_RE.split(text)]
    return [p for p in parts if len(p.split()) >= 1 and p]


def is_list_style_answer(text: str) -> bool:
    """Heuristic: at least 2 non-trivial items and either a comma or an
    'and'/'or' joining them - distinguishes a genuine enumerated answer
    from an ordinary sentence that merely happens to contain "and"."""
    items = split_into_items(text)
    return len(items) >= 2 and bool(re.search(r",|\band\b|\bor\b", text, re.IGNORECASE))


def multi_item_recall(answer: str, correct: str) -> float:
    """For a list-style correct answer, what fraction of its individual
    items can be found (by token overlap) somewhere in the student's
    answer. Returns None if `correct` doesn't look like a list, so the
    caller can fall back to ordinary keyword_recall."""
    if not is_list_style_answer(correct):
        return None
    items = split_into_items(correct)
    if not items:
        return None
    answer_tokens = set(stem_tokens(synonym_expand(tokenize(answer))))
    hits = 0
    for item in items:
        item_tokens = set(stem_tokens(synonym_expand(tokenize(item))))
        if not item_tokens:
            continue
        overlap = len(item_tokens & answer_tokens) / len(item_tokens)
        if overlap >= 0.5:  # at least half of this item's own keywords were used
            hits += 1
    return hits / len(items)


def levenshtein_ratio(a: str, b: str) -> float:
    """Returns a similarity ratio in [0, 1] based on edit distance, using the
    standard library's SequenceMatcher (Ratcliff/Obershelp algorithm), which
    is closely correlated with normalised edit distance and much faster to
    implement safely than a hand-rolled DP table."""
    a, b = normalize(a), normalize(b)
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def synonym_expand(tokens):
    expanded = set(tokens)
    for t in tokens:
        expanded |= SYNONYMS.get(t, set())
    return expanded


def token_overlap_ratio(a: str, b: str) -> float:
    """Jaccard-style overlap between token sets, expanded with synonyms and
    then stemmed, so that near-equivalent wording (including different
    tenses/forms of the same word, e.g. "process" vs "processing") still
    scores highly. Synonym expansion happens on the original word forms
    (the SYNONYMS dictionary is keyed on real words), and stemming is
    applied last so it also catches morphological variants that aren't in
    the synonym dictionary at all."""
    tokens_a = set(stem_tokens(synonym_expand(tokenize(a))))
    tokens_b = set(stem_tokens(synonym_expand(tokenize(b))))
    if not tokens_a and not tokens_b:
        return 1.0
    if not tokens_a or not tokens_b:
        return 0.0
    intersection = tokens_a & tokens_b
    union = tokens_a | tokens_b
    return len(intersection) / len(union) if union else 0.0

def keyword_recall(answer: str, correct: str) -> float:
    """What fraction of the *important* (non-stopword) keywords in the
    correct answer appear (directly, via synonym, or via a shared word
    stem) in the student answer. This rewards a student who names the
    right concepts even if their sentence structure, tense, or word form
    differs completely from the stored answer."""
    correct_tokens = tokenize(correct)
    if not correct_tokens:
        return 1.0
    answer_tokens = synonym_expand(tokenize(answer))
    stemmed_answer_tokens = set(stem_tokens(answer_tokens))
    hits = 0
    for ct in correct_tokens:
        stemmed_ct = stem_word(ct)
        if (ct in answer_tokens
                or stemmed_ct in stemmed_answer_tokens
                or any(ct in SYNONYMS.get(a, set()) for a in answer_tokens)):
            hits += 1
    return hits / len(correct_tokens)

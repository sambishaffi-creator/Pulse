"""AI-written quiz questions, checked against the student's own notes.

The AI provider writes the questions. The application then checks every one of them before it can reach
a student, because a model can write a fluent question whose answer is simply wrong:

  1. Each question must quote the sentence of the notes it is based on, and that quote must really exist
     in the notes (so the AI cannot invent a source).
  2. The correct answer must be supported by the notes (most of its key words must appear in them).
  3. Multiple-choice questions need four different options with the correct one among them.
  4. A second AI pass re-reads each question against the notes and rejects the doubtful ones.
  5. Near-duplicates and questions the student already has are dropped.

Optionally the AI also writes a few questions from its own general knowledge. Those cannot be checked
against the notes, so they are marked "BEYOND YOUR NOTES", checked by the second AI pass only, and capped.

A failed AI call never silently turns into poor questions: if nothing could be generated because the AI
failed, AIGenerationError is raised so that the processing job is retried.
"""
import difflib
import logging
import math
import re

import requests
from flask import current_app

from app.services import ai_service
from app.services.question_engine import _dedup_key, _fingerprint, is_near_duplicate

logger = logging.getLogger(__name__)

BEYOND_NOTES_MARKER = "BEYOND YOUR NOTES"
ALLOWED_TYPES = {"definition", "explanation", "recall", "scenario", "comparison", "multiple_choice"}
ALLOWED_DIFFICULTY = {"easy": "Easy", "medium": "Medium", "hard": "Hard"}
ALLOWED_BLOOM = {"remember", "understand", "apply", "analyze", "evaluate", "create"}
_NOT_SELF_CONTAINED = re.compile(
    r"\b(the (?:above|following) (?:passage|text|excerpt|paragraph)|excerpt|this passage|the passage|"
    r"as (?:mentioned|stated) above|according to the (?:text|notes|excerpt|passage))\b", re.I)
_STOP = {"the", "and", "for", "are", "was", "were", "with", "that", "this", "from", "into", "its", "has", "have",
         "had", "not", "but", "can", "may", "will", "all", "any", "one", "out", "who", "how", "why", "what"}


class AIGenerationError(RuntimeError):
    """The AI could not produce any usable question because its calls failed."""
    permanent = False


class AIConfigurationError(AIGenerationError):
    """The AI provider refused the request because of OUR settings (wrong key, model or address).
    Trying again cannot fix it, so the job stops at once and says what to check."""
    permanent = True


_CONFIG_HINTS = {
    401: "The AI provider rejected the API key (HTTP 401). Check AI_API_KEY",
    403: "The AI provider will not let this key use the model (HTTP 403). Check AI_API_KEY and AI_MODEL",
    404: "The AI provider could not find the model or address (HTTP 404). Check AI_MODEL and AI_BASE_URL",
}


def _config_error(exc):
    """An AIConfigurationError when EVERY configured provider refused because of settings (wrong key, model or
    address), else None. If any provider failed for another reason (rate limit, outage), trying later can help."""
    errors = getattr(exc, "provider_errors", None) or [("Primary", exc)]
    codes = []
    for name, err in errors:
        code = getattr(getattr(err, "response", None), "status_code", None)
        if not (isinstance(err, requests.HTTPError) and code in _CONFIG_HINTS):
            return None
        codes.append((name, code))
    if len(codes) == 1:
        return AIConfigurationError(f"{_CONFIG_HINTS[codes[0][1]]} on the Configuration screen, then upload again.")
    detail = ", ".join(f"{name}: HTTP {code}" for name, code in codes)
    return AIConfigurationError(f"None of the {len(codes)} configured AI providers accepted the request ({detail}). "
                                f"Check their settings on the Configuration screen, then upload again.")


def _cfg(name, default):
    return current_app.config.get(name, default)


def _norm(text):
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


# ---------------------------------------------------------------------------
# Splitting the notes
# ---------------------------------------------------------------------------

def split_into_chunks(text, chunk_chars=5000, max_chunks=12, hard_cap=12000):
    """Cut the notes into pieces for separate AI calls, on paragraph boundaries. If there are more pieces
    than max_chunks, the pieces are made larger (up to hard_cap) so every part of the notes is still covered."""
    text = (text or "").strip()
    if not text:
        return []
    size = max(1000, min(int(chunk_chars), hard_cap))
    size = min(hard_cap, max(size, math.ceil(len(text) / max(1, max_chunks)) + 400))
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n|\n", text) if p.strip()]
    chunks, current = [], ""
    for para in paragraphs:
        while len(para) > size:                      # one huge paragraph: slice it
            cut = para.rfind(". ", 0, size)
            cut = cut + 1 if cut > size // 2 else size
            if current:
                chunks.append(current); current = ""
            chunks.append(para[:cut].strip())
            para = para[cut:].strip()
        if current and len(current) + len(para) + 1 > size:
            chunks.append(current); current = ""
        current = f"{current}\n{para}" if current else para
    if current:
        chunks.append(current)
    chunks = [c for c in chunks if len(c.split()) >= 25]       # skip fragments with nothing to ask about
    return chunks[:max_chunks]


# ---------------------------------------------------------------------------
# Checking one AI-written question
# ---------------------------------------------------------------------------

def _quote_in_notes(quote, chunk_norm):
    qn = _norm(quote)
    if len(qn) < 15:
        return False
    if qn in chunk_norm:
        return True
    match = difflib.SequenceMatcher(None, qn, chunk_norm, autojunk=False).find_longest_match(0, len(qn), 0, len(chunk_norm))
    return match.size >= 0.85 * len(qn)


def _answer_in_notes(answer, chunk_norm):
    tokens = [t for t in _norm(answer).split() if t not in _STOP and (len(t) > 2 or t.isdigit())]
    if not tokens:
        return True
    words = set(chunk_norm.split())
    found = sum(1 for t in tokens if t in words or (len(t) > 4 and t[:-1] in words))
    return found / len(tokens) >= 0.6


def clean_question(raw, chunk_norm=None, beyond_notes=False):
    """Returns (candidate_dict, None) or (None, reason)."""
    if not isinstance(raw, dict):
        return None, "not_an_object"
    text = str(raw.get("question_text") or "").strip()
    answer = str(raw.get("correct_answer") or "").strip()
    if not (15 <= len(text) <= 500):
        return None, "bad_question_length"
    if not (1 <= len(answer) <= 700):
        return None, "bad_answer_length"
    if re.match(r"^\s*\d{1,2}\s*[\).]", text) or "_____)" in text:
        return None, "starts_with_list_marker"
    if _NOT_SELF_CONTAINED.search(text):
        return None, "not_self_contained"
    qtype = str(raw.get("question_type") or "").strip().lower()
    if qtype not in ALLOWED_TYPES:
        qtype = "recall"
    options = None
    if qtype == "multiple_choice":
        opts = raw.get("options")
        if not isinstance(opts, list):
            return None, "mcq_without_options"
        opts = [str(o).strip() for o in opts if str(o).strip()]
        if len(opts) != 4 or len({_norm(o) for o in opts}) != 4 or any(len(o) > 250 for o in opts):
            return None, "mcq_options_invalid"
        match = [o for o in opts if _norm(o) == _norm(answer)]
        if not match:
            return None, "mcq_answer_not_in_options"
        answer, options = match[0], opts
    quote = str(raw.get("source_quote") or "").strip()
    if not beyond_notes:
        if chunk_norm is None or not _quote_in_notes(quote, chunk_norm):
            return None, "quote_not_in_notes"
        if not _answer_in_notes(answer, chunk_norm) and not _answer_in_notes(answer, _norm(quote)):
            return None, "answer_not_supported_by_notes"
    difficulty = ALLOWED_DIFFICULTY.get(str(raw.get("difficulty") or "").strip().lower(), "Medium")
    bloom = str(raw.get("bloom_level") or "").strip().lower()
    bloom = bloom if bloom in ALLOWED_BLOOM else "remember"
    return {
        "question_text": text, "question_type": qtype, "correct_answer": answer, "options": options,
        "difficulty_level": difficulty, "bloom_level": bloom, "source_quote": quote[:1000],
        "explanation": str(raw.get("explanation") or "").strip()[:500],
    }, None


# ---------------------------------------------------------------------------
# AI calls
# ---------------------------------------------------------------------------

_GENERATE_RULES = (
    "You write exam-quality study questions for university students. Use ONLY the supplied NOTES. "
    "Rules: every question must be answerable from the notes alone and be fully self-contained (never say "
    "'the passage', 'the text', 'the excerpt' or 'above'). Test understanding of real concepts, definitions, causes, "
    "processes, comparisons and applications. Never ask about list numbers, headings' numbering, page layout, "
    "or trivial words. One clearly correct answer. Keep answers short (a word, phrase or one or two sentences). "
    "For multiple_choice give exactly 4 distinct plausible options and put the correct one in correct_answer "
    "exactly as written in options. For every question, copy the exact sentence from the NOTES that it is based on "
    "into source_quote. If the notes do not contain enough material, return fewer questions (or an empty list)."
)
_GENERATE_FORMAT = (
    'Return only JSON: {"questions": [{"question_text": "", "question_type": '
    '"definition|explanation|recall|scenario|comparison|multiple_choice", "correct_answer": "", "options": '
    '["", "", "", ""] (multiple_choice only), "difficulty": "Easy|Medium|Hard", "bloom_level": '
    '"remember|understand|apply|analyze|evaluate|create", "source_quote": ""}]}'
)


def _generate_chunk(topic_name, unit_name, chunk, how_many):
    system = f"{_GENERATE_RULES} {_GENERATE_FORMAT}"
    prompt = (f"Unit: {unit_name or 'unknown'}\nTopic: {topic_name or 'unknown'}\n"
              f"Write {how_many} questions with a mix of types and difficulty.\nNOTES:\n{chunk}")
    data = ai_service.json_call(system, prompt, max_output_tokens=3500, timeout=75)
    items = (data or {}).get("questions")
    return items if isinstance(items, list) else []


def _verify(chunk, questions, beyond_notes=False):
    """Second AI pass. Returns a set of indexes the reviewer accepts. Raises on call failure."""
    if not questions:
        return set()
    listing = "\n".join(
        f"{i}. Q: {q['question_text']} | ANSWER: {q['correct_answer']}"
        + (f" | OPTIONS: {q['options']}" if q.get("options") else "") for i, q in enumerate(questions))
    if beyond_notes:
        system = ("You are a strict fact-checker for exam questions. For each numbered question decide if the answer is "
                  "factually correct, widely established, unambiguous, and the question is clearly worded. Reject anything "
                  "you are not highly confident about, or that depends on a country, date or opinion that is not stated. "
                  'Return only JSON: {"results": [{"id": 0, "ok": true}]}')
        prompt = f"QUESTIONS:\n{listing}"
    else:
        system = ("You are a strict exam reviewer. For each numbered question decide if (a) it can be answered from the NOTES "
                  "alone, (b) the given answer is correct and fully supported by the NOTES, (c) for multiple choice exactly one "
                  "option is correct, (d) the wording is clear and self-contained. Reject if any check fails. "
                  'Return only JSON: {"results": [{"id": 0, "ok": true}]}')
        prompt = f"NOTES:\n{chunk}\n\nQUESTIONS:\n{listing}"
    data = ai_service.json_call(system, prompt, max_output_tokens=1200, timeout=60)
    results = (data or {}).get("results")
    if not isinstance(results, list):
        raise AIGenerationError("The reviewer reply was not in the expected format.")
    ok = set()
    for r in results:
        if isinstance(r, dict) and r.get("ok") is True:
            try:
                ok.add(int(r.get("id")))
            except (TypeError, ValueError):
                pass
    return ok


def _to_candidate(cleaned, *, verified, beyond_notes=False):
    explanation = cleaned.get("explanation") or ""
    if beyond_notes:
        excerpt = f"{BEYOND_NOTES_MARKER} (AI general knowledge, not from your notes). {explanation}".strip()
        score, issues = 0.72, ["beyond_notes_not_checked_against_notes"]
    else:
        excerpt = cleaned.get("source_quote") or ""
        score, issues = (0.9, []) if verified else (0.6, ["second_ai_review_unavailable"])
    return {
        "question_text": cleaned["question_text"], "question_type": cleaned["question_type"],
        "correct_answer": cleaned["correct_answer"], "options": cleaned["options"],
        "difficulty_level": cleaned["difficulty_level"], "quality_score": score,
        "source_hash": _fingerprint(cleaned["question_text"]),
        "validation": {"overall_score": score, "bloom_level": cleaned["bloom_level"], "issues": issues, "method": "ai"},
        "source_excerpt": excerpt[:1000], "sentence": (cleaned.get("source_quote") or "")[:1000],
        "provenance_type": "ai_general_knowledge" if beyond_notes else "document_derived",
    }


def _generate_beyond(topic_name, unit_name, headings, how_many):
    system = (
        "You write exam-quality study questions for Kenyan university students from your OWN general knowledge. "
        "The student has notes on the topic below; write questions on the SAME subject that go beyond those notes, "
        "including real-life applications. Only use facts you are highly confident are correct and widely established; "
        "avoid statistics, dates, laws and names unless certain. One clearly correct answer, short answers, fully "
        "self-contained. For multiple_choice give exactly 4 distinct options with the correct one in correct_answer "
        'exactly as written in options. Return only JSON: {"questions": [{"question_text": "", "question_type": '
        '"definition|explanation|recall|scenario|comparison|multiple_choice", "correct_answer": "", "options": [] '
        '(multiple_choice only), "difficulty": "Easy|Medium|Hard", "bloom_level": "remember|understand|apply|analyze|'
        'evaluate|create", "explanation": "one sentence on why the answer is right"}]}'
    )
    prompt = (f"Unit: {unit_name or 'unknown'}\nTopic: {topic_name or 'unknown'}\n"
              f"Sections in the student's notes: {', '.join(headings[:25]) or 'not available'}\n"
              f"Write {how_many} questions.")
    data = ai_service.json_call(system, prompt, max_output_tokens=2500, timeout=75)
    items = (data or {}).get("questions")
    return items if isinstance(items, list) else []


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def generate_ai_questions(text, topic_name, unit_name, existing_keys=(), headings=(), max_total=None, extra_n=None):
    """Returns (candidates, stats). candidates match the dicts the processing job stores."""
    max_total = int(max_total if max_total is not None else _cfg("AI_QUESTION_MAX_PER_UPLOAD", 60))
    extra_n = int(extra_n if extra_n is not None else _cfg("AI_EXTRA_QUESTIONS", 8))
    verify = bool(_cfg("AI_QUESTION_VERIFY", True))
    chunks = split_into_chunks(text, _cfg("AI_QUESTION_CHUNK_CHARS", 5000), _cfg("AI_QUESTION_MAX_CALLS", 12))
    stats = {"chunks": len(chunks), "chunks_failed": 0, "asked": 0, "rejected": {}, "accepted": 0,
             "beyond_notes": 0, "unverified": 0, "providers": {}}
    seen = list(existing_keys)
    accepted, errors = [], []

    def reject(reason):
        stats["rejected"][reason] = stats["rejected"].get(reason, 0) + 1

    per_chunk = max(3, min(10, math.ceil(max_total / max(1, len(chunks)))))
    for chunk in chunks:
        if len(accepted) >= max_total:
            break
        chunk_norm = _norm(chunk)
        try:
            raw_items = _generate_chunk(topic_name, unit_name, chunk, min(12, math.ceil(per_chunk * 1.4)))
        except Exception as exc:                                    # network, quota, bad key ...
            permanent = _config_error(exc)
            if permanent:
                logger.warning("[ai-questions] stopping: %s", permanent)
                raise permanent from exc
            logger.warning("[ai-questions] generation call failed: %s", exc)
            stats["chunks_failed"] += 1
            errors.append(exc)
            continue
        used = ai_service.last_provider_name()
        if used:
            stats["providers"][used] = stats["providers"].get(used, 0) + 1
        stats["asked"] += len(raw_items)
        cleaned = []
        for raw in raw_items:
            q, reason = clean_question(raw, chunk_norm)
            if q is None:
                reject(reason)
            else:
                cleaned.append(q)
        verified_ok, verified_ran = set(range(len(cleaned))), False
        if verify and cleaned:
            try:
                verified_ok, verified_ran = _verify(chunk, cleaned), True
            except Exception as exc:
                logger.warning("[ai-questions] review call failed: %s", exc)
        for i, q in enumerate(cleaned):
            if verify and verified_ran and i not in verified_ok:
                reject("rejected_by_second_ai_review")
                continue
            key = _dedup_key(q["question_text"], q["correct_answer"])
            if is_near_duplicate(key, seen):
                reject("duplicate")
                continue
            seen.append(key)
            is_verified = bool(verify and verified_ran) or not verify
            if not is_verified:
                stats["unverified"] += 1
            accepted.append(_to_candidate(q, verified=is_verified))
            if len(accepted) >= max_total:
                break

    if extra_n > 0 and accepted:
        try:
            raw_items = _generate_beyond(topic_name, unit_name, list(headings), extra_n)
            cleaned = [q for q, _ in (clean_question(r, None, beyond_notes=True) for r in raw_items) if q]
            ok = _verify("", cleaned, beyond_notes=True) if cleaned else set()   # unreviewed general knowledge is never kept
            for i, q in enumerate(cleaned[:extra_n]):
                if i not in ok:
                    reject("beyond_notes_rejected_by_review")
                    continue
                key = _dedup_key(q["question_text"], q["correct_answer"])
                if is_near_duplicate(key, seen):
                    reject("duplicate")
                    continue
                seen.append(key)
                accepted.append(_to_candidate(q, verified=True, beyond_notes=True))
                stats["beyond_notes"] += 1
        except Exception as exc:
            logger.warning("[ai-questions] beyond-notes questions skipped: %s", exc)

    stats["accepted"] = len(accepted)
    if not accepted and errors:
        raise AIGenerationError(f"The AI provider failed on every request: {errors[-1]}")
    logger.info("[ai-questions] %s", stats)
    return accepted, stats

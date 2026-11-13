"""Optional production LLM gateway for StudyPulse.

The application remains functional without an LLM. When AI_PROVIDER and
AI_API_KEY are configured, this service uses an OpenAI-compatible Responses API
endpoint for natural-language tutoring, assignment analysis, and study-session
objective generation. The deterministic StudyPulse engines remain authoritative
for mastery, scheduling, grading, and source-grounded question validation.
"""
import json
import threading
import time
import os
import requests
from flask import current_app

DEFAULT_BASE_URL = "https://api.openai.com/v1"


def _cfg(name, default=""):
    """Read an AI_* setting from the Flask config (populated from the
    environment by config.py, like every other integration) and fall back to
    the raw environment only when called outside an application context."""
    try:
        return current_app.config.get(name, default)
    except RuntimeError:
        return os.environ.get(name, default)


def _switch_on():
    return str(_cfg("AI_ENABLED", "true")).lower() in {"1", "true", "yes", "on"}


def primary_enabled():
    """The primary provider (AI_API_KEY + AI_MODEL). Embeddings use only this one: vectors made by different
    models cannot be compared with each other, so they are never switched between providers."""
    return bool(_cfg("AI_API_KEY")) and bool(_cfg("AI_MODEL")) and _switch_on()


def _request_user():
    from flask import g, has_request_context
    return getattr(g, "current_user", None) if has_request_context() else None


def user_opted_out(user=None):
    """True when this student has chosen that none of their content may go to an external AI."""
    user = user if user is not None else _request_user()
    return bool(user is not None and getattr(user, "ai_processing_opt_out", False))


def enabled_for(user=None):
    """Like enabled(), but also respects the student's opt-out (use in background jobs with an explicit owner)."""
    return bool(providers()) and not user_opted_out(user)


def enabled():
    """AI is on when at least one provider (primary or a fallback) is fully configured. There is no built-in
    default model name: guessing one would silently send requests to a model that may not exist."""
    return enabled_for()


GEMINI_HOST = "generativelanguage.googleapis.com"


def _is_gemini(base_url):
    return GEMINI_HOST in str(base_url or "").lower()


def _style():
    """Which request format the provider speaks.

    "responses" is OpenAI's newer format. "chat" is the older /chat/completions
    format that almost every other provider (Gemini, Groq, OpenRouter, DeepSeek,
    Mistral, local Ollama, ...) offers through an OpenAI-compatible URL.
    """
    # Gemini has no /responses endpoint, so a Gemini address always uses "chat". Without this, leaving the
    # default AI_API_STYLE=responses (which .env.example ships) sends every request to a URL that does not exist (404).
    if _is_gemini(_cfg("AI_BASE_URL")):
        return "chat"
    return "chat" if str(_cfg("AI_API_STYLE", "responses")).strip().lower() == "chat" else "responses"


def _endpoint():
    suffix = "/chat/completions" if _style() == "chat" else "/responses"
    return str(_cfg("AI_BASE_URL") or DEFAULT_BASE_URL).rstrip("/") + suffix


def _model():
    return _cfg("AI_MODEL")


_SLOTS = (("primary", "AI_", "Primary"), ("fallback1", "AI_FALLBACK_1_", "Fallback 1"),
          ("fallback2", "AI_FALLBACK_2_", "Fallback 2"), ("fallback3", "AI_FALLBACK_3_", "Fallback 3"))
_cooldown = {}                       # slot -> time until which that provider is skipped after a failure
_state = threading.local()           # which provider answered the last call on this thread
_now = time.time


def providers():
    """Configured AI providers in the order they are tried: the primary, then fallback 1, 2 and 3.
    A fallback needs its own API key, model AND base URL (its key is never sent to the primary's address)."""
    if not _switch_on():
        return []
    found = []
    for slot, prefix, label in _SLOTS:
        key, model = _cfg(prefix + "API_KEY"), _cfg(prefix + "MODEL")
        if not key or not model:
            continue
        if slot == "primary":
            base, style, name = str(_cfg("AI_BASE_URL") or DEFAULT_BASE_URL), _style(), label
        else:
            base = str(_cfg(prefix + "BASE_URL") or "")
            if not base:
                continue
            style = "responses" if str(_cfg(prefix + "API_STYLE", "chat")).strip().lower() == "responses" and not _is_gemini(base) else "chat"
            name = str(_cfg(prefix + "NAME") or label)
        found.append({"slot": slot, "name": name, "base_url": base.rstrip("/"), "api_key": key, "model": model, "style": style})
    return found


def last_provider_name():
    return getattr(_state, "name", None)


def reset_failover_state():
    _cooldown.clear()
    _state.name = None


def _cooldown_seconds(exc):
    code = getattr(getattr(exc, "response", None), "status_code", 0) or 0
    if code in (401, 403, 404):
        return 600                    # a settings problem: do not try this provider again for a while
    if code == 429 or code >= 500 or isinstance(exc, (requests.Timeout, requests.ConnectionError)):
        return 60                     # rate limited or down: give it a minute
    return 0


def _ordered(plist):
    """Providers that are not cooling down come first. If all are cooling down, try them all in order anyway."""
    ready = [p for p in plist if p is None or _cooldown.get(p["slot"], 0) <= _now()]
    return ready or plist


def _extract_text(payload):
    if isinstance(payload.get("output_text"), str):
        return payload["output_text"].strip()
    parts = []
    for item in payload.get("output", []) or []:
        for content in item.get("content", []) or []:
            if content.get("type") in {"output_text", "text"} and content.get("text"):
                parts.append(content["text"])
    return "\n".join(parts).strip()


def _extract_chat_text(payload):
    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        return ""
    if isinstance(content, list):          # some providers return a list of parts
        content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return str(content or "").strip()


def _within_budget():
    """Count this call against the daily AI budget. False = over budget, so do not call the provider."""
    from flask import g, has_request_context
    from app.services import throttle
    if user_opted_out():          # the ONE gate every outbound AI/embedding request passes through
        return False
    total = int(_cfg("AI_DAILY_CALL_LIMIT", 0) or 0)
    per_user = int(_cfg("AI_DAILY_CALLS_PER_USER", 0) or 0)
    user = getattr(g, "current_user", None) if has_request_context() else None
    try:
        if per_user and user is not None and not throttle.record("ai-user-day", user.id, f"{per_user} per day"):
            current_app.logger.warning("[ai] user %s reached the daily AI limit (%s calls)", user.id, per_user)
            return False
        if total and not throttle.record("ai-global-day", "all", f"{total} per day"):
            current_app.logger.warning("[ai] the daily AI budget of %s calls is used up; AI features fall back until tomorrow", total)
            return False
    except Exception as exc:        # a broken counter must never take the AI (or the page) down
        current_app.logger.warning("[ai] budget counter unavailable (%s); not limiting this call", exc)
    return True


def _call(instructions, user_input, *, max_output_tokens=900, timeout=45, provider=None):
    """One request to one provider. provider=None means the primary one from AI_* settings."""
    if not _within_budget():
        return None
    if provider is None:
        if not primary_enabled():
            return None
        style, model, endpoint, key = _style(), _model(), _endpoint(), _cfg("AI_API_KEY")
    else:
        style, model, key = provider["style"], provider["model"], provider["api_key"]
        endpoint = provider["base_url"] + ("/chat/completions" if style == "chat" else "/responses")
    if style == "chat":
        limit = max_output_tokens
        if _is_gemini(endpoint):
            # Gemini's "thinking" models count their private reasoning against this limit, so a small limit can leave
            # an empty or half-finished answer (and broken JSON). It is only a ceiling, so give it room.
            limit = min(8192, max_output_tokens * 3 + 512)
        body = {
            "model": model,
            "messages": [{"role": "system", "content": instructions}, {"role": "user", "content": user_input}],
            # OpenAI's newest models want max_completion_tokens; everyone else uses max_tokens.
            str(_cfg("AI_CHAT_TOKEN_PARAM", "max_tokens") or "max_tokens"): limit,
        }
    else:
        body = {"model": model, "instructions": instructions, "input": user_input, "max_output_tokens": max_output_tokens}
    response = requests.post(endpoint, headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                             json=body, timeout=timeout)
    response.raise_for_status()
    payload = response.json()
    if style != "chat":
        return _extract_text(payload)
    text = _extract_chat_text(payload)
    try:
        finish = payload["choices"][0].get("finish_reason")
    except (KeyError, IndexError, TypeError, AttributeError):
        finish = None
    if finish == "length":
        try:
            current_app.logger.warning("[ai] %s cut its reply off at the token limit%s. Use a larger limit or a model that thinks less.",
                                       model, " (empty: its reasoning used the whole budget)" if not text else "")
        except RuntimeError:
            pass
    return text


def _json_object(text):
    if not text:
        return None
    raw=str(text).strip()
    if raw.startswith("```"):
        raw=raw[3:]
        if raw.lstrip().startswith("json"):
            raw=raw.lstrip()[4:]
        raw=raw.strip().rstrip("`").strip()
    for candidate in (raw, raw[raw.find("{"):raw.rfind("}") + 1] if "{" in raw and "}" in raw else ""):
        # the second try handles replies like "Here is the JSON: {...} Hope this helps!"
        try:
            value=json.loads(candidate)
            return value if isinstance(value,dict) else None
        except Exception:
            continue
    return None


_sleep = time.sleep


def _retry_one(instructions, user_input, max_output_tokens, timeout, attempts, extra):
    """Up to `attempts` tries against ONE provider, waiting out rate limits and temporary errors."""
    last = None
    for attempt in range(1, attempts + 1):
        try:
            return _call(instructions, user_input, max_output_tokens=max_output_tokens, timeout=timeout, **extra)
        except requests.HTTPError as exc:
            status = getattr(exc.response, "status_code", 0) or 0
            if status != 429 and status < 500:
                raise
            last = exc
            wait = 5 * attempt
            try:
                wait = min(30, int(float(exc.response.headers.get("Retry-After", wait))))
            except (TypeError, ValueError, AttributeError):
                pass
        except (requests.Timeout, requests.ConnectionError) as exc:
            last = exc
            wait = 3 * attempt
        if attempt < attempts:
            _sleep(wait)
    raise last


def call_with_retry(instructions, user_input, *, max_output_tokens=900, timeout=45, attempts=3):
    """Ask the AI, using the fallback chain. Each provider gets a few tries (waiting out rate limits); when one
    cannot answer, the next configured provider is tried. A provider that just failed is skipped for a while so
    one outage does not slow every later request. Raises the last error, with `.provider_errors` listing all of them."""
    plist = _ordered(providers() or [None])
    errors = []
    for index, provider in enumerate(plist):
        last_one = index == len(plist) - 1
        extra = {} if provider is None else {"provider": provider}
        try:
            result = _retry_one(instructions, user_input, max_output_tokens, timeout,
                                attempts if last_one else min(attempts, 2), extra)
        except Exception as exc:                                    # any failure: try the next provider
            name = provider["name"] if provider else "Primary"
            errors.append((name, exc))
            _cooldown[(provider or {"slot": "primary"})["slot"]] = _now() + _cooldown_seconds(exc)
            if not last_one:
                current_app.logger.warning("[ai] %s failed (%s); trying %s", name, type(exc).__name__,
                                           plist[index + 1]["name"])
            continue
        _cooldown.pop((provider or {"slot": "primary"})["slot"], None)
        _state.name = provider["name"] if provider else "Primary"
        return result
    last = errors[-1][1]
    try:
        last.provider_errors = errors
    except AttributeError:
        pass
    raise last


def ask(instructions, user_input, *, max_output_tokens=900, timeout=45):
    """For features a person is waiting on (marking, copilot, session plans): uses the fallback chain but never
    sleeps and retries; a failing provider is simply skipped in favour of the next one."""
    return call_with_retry(instructions, user_input, max_output_tokens=max_output_tokens, timeout=timeout, attempts=1)


def json_call(instructions, user_input, *, max_output_tokens=2500, timeout=60):
    """Ask the AI for a JSON object. Returns a dict, or None when the reply is not valid JSON."""
    return _json_object(call_with_retry(instructions, user_input, max_output_tokens=max_output_tokens, timeout=timeout))


def session_enrichment(topic, section, source_chunk):
    """Real-life examples and extra facts that go BEYOND the student's notes (AI general knowledge).
    Always shown to the student labelled as outside material."""
    instructions = (
        "You are StudyPulse's enrichment tutor for Kenyan university students. The student is studying the section "
        "below. Add material that goes BEYOND the notes: real-life examples (use Kenyan or East African settings "
        "where natural) and extra well-established facts that deepen understanding. Never contradict the notes. "
        "Only include facts you are highly confident are accurate and widely established; do not include "
        "statistics, dates, laws or names unless you are certain. "
        'Return JSON: {"real_life_examples": [up to 3 strings], "extra_facts": [up to 4 strings], "confidence": 0-1}.'
    )
    prompt = f"Topic: {topic}\nSection: {section}\nSTUDENT NOTES:\n{str(source_chunk)[:6000]}"
    data = json_call(instructions, prompt, max_output_tokens=1200, timeout=45)
    if not data:
        return None
    out = {}
    for key, cap in (("real_life_examples", 3), ("extra_facts", 4)):
        items = data.get(key)
        out[key] = [str(x).strip()[:600] for x in (items if isinstance(items, list) else []) if str(x).strip()][:cap]
    if not out["real_life_examples"] and not out["extra_facts"]:
        return None
    try:
        out["confidence"] = max(0.0, min(1.0, float(data.get("confidence", 0.5))))
    except (TypeError, ValueError):
        out["confidence"] = 0.5
    return out


def session_environment(topic, section, source_chunk, mastery, difficulty, recent_score=None, activity_type=None):
    instructions=(
        "You are StudyPulse's learning-environment planner. Use ONLY the supplied source excerpt for factual course content. "
        "Return JSON with objective, action, success_check, summary, explanations, examples, common_mistakes, self_check, activity_type, confidence. "
        "activity_type must be read_explain, worked_example, retrieval_practice, compare_contrast, problem_solving, or teach_back. "
        "Do not invent facts, formulas, examples, terminology or claims absent from the excerpt. If the excerpt is insufficient, say so. "
        "Confidence must be between 0 and 1 and represent how strongly the response is grounded in the supplied excerpt."
    )
    prompt=(f"Topic: {topic}\nSection: {section}\nMastery: {mastery}\nDifficulty: {difficulty}\n"
            f"Recent quiz score: {recent_score if recent_score is not None else 'unknown'}\n"
            f"Preferred activity: {activity_type or 'auto'}\nSOURCE EXCERPT:\n{source_chunk[:12000]}")
    data=_json_object(ask(instructions,prompt,max_output_tokens=1500))
    if not data:return None
    required=['objective','action','success_check','summary','explanations','examples','common_mistakes','self_check','activity_type','confidence']
    if any(k not in data for k in required):return None
    try:data['confidence']=max(0,min(1,float(data['confidence'])))
    except Exception:return None
    allowed={'read_explain','worked_example','retrieval_practice','compare_contrast','problem_solving','teach_back'}
    if data.get('activity_type') not in allowed:data['activity_type']='read_explain'
    for k in ['summary','explanations','examples','common_mistakes','self_check']:
        if not isinstance(data[k],list):data[k]=[]
        data[k]=[str(x)[:700] for x in data[k][:6] if str(x).strip()]
    for k in ['objective','action','success_check']:data[k]=str(data[k])[:1200]
    return data


def tutor(question, mode, context):
    instructions = (
        "You are StudyPulse AI Tutor. Be educational, concise, and source-aware. "
        "Do not invent facts from missing course material. In tutor mode use Socratic guidance; "
        "in examiner mode ask for reasoning and identify misconceptions; in explain mode explain "
        "the concept with a small example and self-check. Never claim to know a student's private data "
        "beyond the supplied context. Return plain text."
    )
    return ask(instructions, f"Mode: {mode}\nStudent context: {context}\nStudent request: {question}")


def assignment_analysis(text, title):
    instructions = (
        "You are StudyPulse's academic assignment analyzer. Extract explicit requirements only. "
        "Return JSON with keys requirements (array of objects with text, marks, action, evidence_needed), "
        "coverage_guidance (string), and ambiguities (array). Do not invent requirements."
    )
    raw = ask(instructions, f"Title: {title}\nAssignment:\n{text[:18000]}", max_output_tokens=1400)
    if not raw:
        return None
    try:
        raw = raw.strip().removeprefix("```json").removesuffix("```").strip()
        return json.loads(raw)
    except Exception:
        return None


def session_objective(topic_name, section_title, section_text, mastery, difficulty, prior_score=None):
    instructions = (
        "You are StudyPulse's learning-objective planner. Create one precise study-session allocation "
        "from the supplied source section. The output must be JSON with keys objective, action, success_check. "
        "Objective must describe exactly what the student should learn in this session, not the whole topic. "
        "Action should be a concrete sequence such as read, annotate, derive, compare, or practice. "
        "Success_check must be observable. Stay strictly grounded in the supplied section."
    )
    prompt = (
        f"Topic: {topic_name}\nSection: {section_title}\nMastery: {mastery}%\nDifficulty: {difficulty}\n"
        f"Previous quiz score: {prior_score if prior_score is not None else 'none'}\n"
        f"Source section:\n{section_text[:9000]}"
    )
    raw = ask(instructions, prompt, max_output_tokens=500)
    if not raw:
        return None
    try:
        raw = raw.strip().removeprefix("```json").removesuffix("```").strip()
        data = json.loads(raw)
        if not all(isinstance(data.get(k), str) and data[k].strip() for k in ("objective", "action", "success_check")):
            return None
        return {k: data[k].strip() for k in ("objective", "action", "success_check")}
    except Exception:
        return None

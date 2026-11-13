# StudyPulse AI Layer — V11

StudyPulse now has an optional production LLM layer while keeping deterministic learning logic authoritative.

## What the LLM does
- AI Tutor: natural-language explanation, Socratic tutoring and examiner interaction.
- Assignment Analyzer: extracts explicit requirements and ambiguities from assignment text.
- Session Objective Planner: converts the exact allocated source excerpt + mastery context into a precise objective, action and observable success check.

## What remains deterministic
- Mastery calculations.
- Fuzzy urgency and timetable slot placement.
- Exact availability/blackout handling.
- Source-grounded question validation.
- Quiz grading and progression.
- Spaced repetition.

This separation prevents an LLM from silently inventing schedule facts or marking answers as correct.

## Configuration
Set `AI_API_KEY`. Optional:
- `AI_BASE_URL` (default `https://api.openai.com/v1`)
- `AI_MODEL` (default `gpt-5.6-luna`)
- `AI_ENABLED=true`

If the key is absent or an AI request fails, the system falls back to deterministic behaviour rather than failing a student's study plan.

## Exact session allocation
Each generated session now stores:
- the source section
- an exact start/end offset within that section
- a study objective
- a concrete study action
- an observable success check
- an allocation reason
- whether AI refined the allocation

The deterministic allocator chooses the material first; the optional LLM only refines the educational objective from that exact source chunk.

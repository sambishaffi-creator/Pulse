# StudyPulse V12 — AI Learning Environment

V12 extends exact session allocation into a complete guided learning environment.

## Per-session contract

Every generated session can contain:
- exact date/time/duration
- topic
- bounded source section and character range
- learning objective
- activity type
- study action
- observable success check
- allocation reason
- AI confidence
- source-grounded summary/explanations/examples/common mistakes/self-check
- validated practice questions

## Activity adaptation

The deterministic fallback uses mastery/recent quiz evidence:
- weak mastery → `read_explain`
- developing mastery → `retrieval_practice`
- good but incomplete mastery → `worked_example`
- very strong mastery → `problem_solving`

When AI is configured, the LLM may refine the activity while remaining inside the allowed taxonomy and supplied source excerpt.

## Source grounding and retrieval

`SourceFragment` records document, section, page, paragraph, offsets, hash and text. The tutor retrieves relevant fragments only from topics owned by the authenticated student.

## Human review

`AIReviewItem` supports review of:
- low-confidence session environments
- low-validation generated questions

Admin review statuses are `open`, `approved`, `needs_revision`, and `rejected`.

## Safety boundary

The LLM does not control:
- exact clock-time scheduling
- authorization
- quiz grading
- mastery calculations
- source-grounded question validation

If AI is disabled or unavailable, deterministic fallbacks keep the learning workflow functional.

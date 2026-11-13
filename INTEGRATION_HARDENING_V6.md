# StudyPulse Integration & Hardening v6

This release connects the expanded intelligence layer to the existing academic pipeline instead of treating the features as isolated demo modules.

## Integrated flows

- Quiz submission now updates `Topic.last_studied` and creates/updates a spaced-repetition `ReviewItem` using the quiz score.
- Adaptive schedule regeneration continues after quiz completion, so mastery changes influence future study planning.
- Smart recovery reflows overdue pending sessions using the student's configured daily study capacity and prioritises overdue work, exam proximity and weak mastery.
- Knowledge-graph nodes are synchronised from the real Topic records and inherit live mastery values; prerequisite edges have a protected CRUD entry point.
- Exam simulations draw from the real question bank for the student's owned topics/unit instead of only previously attempted questions.
- Assignment analysis produces a persistent checklist with optional marks and coverage tracking.
- AI Tutor requests can include a real StudyPulse topic ID so the response layer receives topic/mastery context.
- Institution analytics calculates an actual aggregated high-risk student count instead of a hard-coded value.
- The Intelligence Hub exposes recovery, assignments and knowledge-graph surfaces.
- Admin navigation exposes Institution Intelligence.
- Feature-model tables are explicitly registered during database bootstrap so new installations create the extended schema.

## Still intentionally provider-dependent

Google/Microsoft calendar OAuth, production LLM inference, WebAuthn/passkeys and full 2FA enrollment require provider credentials/libraries and are not represented as working integrations until those dependencies are configured.

## Validation

- Python backend `compileall` passes.
- OTP/reset-secret scans found no plaintext OTP logging or demo reset-token exposure in application code.
- Full Vite production build was not run because `frontend/node_modules` is absent in the offline build environment.

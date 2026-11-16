# StudyPulse V19: release notes

This archive is the complete system (backend, frontend, migrations, tests, documents). Nothing is applied separately.

## Start here
- `StudyPulse_Algorithms_and_Roadmap.docx`: every algorithm by name, worked examples, audit against the handover, constants, roadmap.
- `StudyPulse_Pilot_Protocol.docx`: one-page protocol for the learning-impact pilot.
- `docs/ARCHITECTURE_OWN_LOGIC_VS_AI.svg`: one-page diagram of what is your own logic and what is AI.

## Verified for this release
- Backend: 630 tests pass (`cd backend && python -m pytest -q`). The full run takes several minutes; run it in groups if your shell has a time limit.
- Frontend: 223 tests pass (`cd frontend && npm ci && npx vitest run`), production build succeeds (`npx vite build`).
- Migrations `20261111_01` to `20261114_01` upgrade, run twice safely and downgrade from the original V18 schema.
- The pulse animation was stepped in Chromium on the production build: the tile and wordmark never move; the wave rises on the beat.

## Deploying
- Database: the normal startup runs Alembic then the schema bridge; no manual step.
- Scheduled jobs: the existing cron endpoint `/cron/<secret>` runs every registered job, including the new `pilot_readiness_snapshots`. No new cron entry is needed.
- AI: nothing changes. Students can opt out in Privacy & Data; the core learning functions work with AI switched off.

## Not done / known limits
- The pilot has not been run, so no accuracy or impact claims are made. Constants are reasoned, not fitted.
- Generated questions are checked against the student's notes, not for academic correctness.
- The privacy policy text needs legal review (including Kenya's Data Protection Act, 2019).
- Assigning a student to the control group only changes how results are analysed.
- No load test has been run; offline use is not supported beyond the app shell.
- This tree is based on the supplied V18. If a newer working copy (for example V44) exists, apply this repository's commits to it with git and re-run the tests.

## History
`git log` shows the original V18 baseline as the first commit (tag `v18-baseline`) with this work on top.

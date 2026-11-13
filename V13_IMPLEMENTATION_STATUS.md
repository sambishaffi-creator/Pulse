# StudyPulse V13 — Implementation Status

## First production vertical slice implemented

This revision begins the actual V13 implementation rather than treating the
V13 specification as a checklist only.

### Implemented

- **Canonical evidence layer**
  - `EvidenceEvent` stores assessment and learner evidence independently from
    mutable topic mastery.
  - Quiz submission now records a `quiz_result` evidence event.
- **Evidence-based prioritisation engine**
  - `app/services/decision_engine.py` is the canonical priority calculator.
  - Priority is explicitly distinct from mastery.
  - Components include mastery gap, exam urgency, performance trend, missed
    activity, misconception evidence, knowledge decay, spaced-review due
    state, confidence calibration and evidence freshness.
  - Levels are `URGENT`, `HIGH`, `MEDIUM`, `LOW`, `MAINTAIN`, `DEFERRED`.
- **Explainability**
  - `/api/decision-engine/priorities/<topic_id>/why` exposes the evidence,
    weighted components, reasons and recommended action.
- **Persistent priority decisions**
  - Every persisted decision stores score, level, evidence, reasons,
    recommended action, expected benefit, estimated time, confidence and
    engine version.
- **Persistent misconception records**
  - Incorrect assessment responses create/update a topic-level misconception
    record. The system does not claim semantic understanding when no concept
    metadata exists; it records a question-level diagnostic key instead.
- **Scheduler integration**
  - Existing timetable generation now receives V13 priority scores and gives
    scarce time to higher-priority topics first.
- **Database migration foundation**
  - Added an explicit Alembic/Flask-Migrate structure and a non-destructive V13
    migration for the three new persistence tables.
- **Regression test coverage**
  - Added tests for priority-level ordering and persisted, non-mastery priority
    decisions.

### Verification performed in this build environment

- Python `compileall` passes for backend application, tests and migrations.
- Full pytest execution is **blocked in this environment** because the Python
  dependencies from `backend/requirements.txt` are not installed and this
  environment has no package-index/network access.
- Therefore this revision does **not** claim that runtime tests passed.

## Next V13 implementation order

1. Rich learner model and evidence aggregation.
2. Real knowledge graph: objectives, concepts, prerequisites and evidence links.
3. Activity selector with exact source/page/section/task/success criteria.
4. Adaptive scheduler completion and timer/behaviour evidence.
5. Past-paper provenance, blueprint discovery and authentic-content controls.
6. Mock-exam engine, diagnosis and exam-readiness model.
7. Academic debt, decay, confidence calibration, error-pattern and what-if
   engines.
8. Curriculum/resource gap detection and resource-quality intelligence.
9. Teacher/institution workflows, grounded copilot and human-review queues.
10. End-to-end, failure, integrity, performance, accessibility and security
    verification.

No item above is marked implemented until there is executable code and a
verifiable acceptance test for it.

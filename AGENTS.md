# AGENTS.md: StudyPulse working guide

Purpose: keep every session fast and cheap. Read this file first. Do NOT re-read the whole codebase.

## Working rules (token discipline)
1. The full zip is read ONCE. After that, the "Project map" below is the source of truth.
2. To fix something: look up the topic in the map, open only that file/line range (`grep -n`, `sed -n 'A,Bp'`), edit with a targeted replace.
3. Never `cat` large files, lockfiles, `node_modules`, build output, or logs. Use `grep`, `head`, `tail`.
4. After every fix, add one line to the "Change log" and update the map if files moved.
5. Show working in simple beginner steps when maths is involved. Keep summaries compact.
6. Ask for new context only when the map cannot answer.

## Known issue: super admin login (fixed in V19 patch 1, awaiting confirmation on the live site)
- Symptom: build succeeds, super admin login returns "Invalid email or password" although the password was hashed.
- Root cause: `POST /api/auth/login` lower-cases and trims the typed email, but `init_db.py` stored `SUPERADMIN_EMAIL` exactly as typed in the environment. A capital letter or stray space there means the stored email can never match.
- Second trap: the super admin is created ONCE. Editing `SUPERADMIN_EMAIL` or `SUPERADMIN_PASSWORD` later changes nothing for the existing account.
- Fix: `init_db.py` now normalises the email at seed time AND repairs an existing account at every startup. `reset_superadmin_password.py` now also normalises the email and prints the exact stored value.
- If login still fails after redeploy, check in this order: (1) run `python reset_superadmin_password.py` in the Render shell and sign in with the email it prints; (2) `DATABASE_URL` points at the same database the app uses; (3) `JWT_SECRET_KEY` and `SECRET_KEY` are set; (4) `SESSION_COOKIE_SECURE=true` only works over HTTPS and the frontend/API domains allow cookies.

## Project map (use this instead of re-reading)
Stack: Flask backend (`backend/`), React + Vite frontend (`frontend/`), PostgreSQL, Docker, Render (`render.yaml`, `Dockerfile.render`), Alembic migrations (`backend/migrations/`, `backend/alembic/`).

| Topic | Go to |
|---|---|
| Startup order | `backend/startup.py` -> `init_db.bootstrap(app)` |
| Super admin create / repair | `backend/init_db.py` (`bootstrap`, `_normalise_superadmin_email`, `_sync_superadmin_email`) |
| Super admin password reset | `backend/reset_superadmin_password.py` |
| Login, register, OTP, reset | `backend/app/routes/auth.py` (`login` ~line 178) |
| Password hashing (bcrypt) | `backend/app/utils/auth_utils.py` (`hash_password`, `verify_password`, `issue_token`) |
| Cookies, CSRF, sessions | `backend/app/services/security.py` |
| Protected-account rules | `backend/app/services/superadmin_guard.py`, `backend/app/routes/superadmin.py` |
| Settings / env variables | `backend/config.py`, `backend/.env.example`, `render.yaml` |
| Models | `backend/app/models.py`, `backend/app/feature_models.py` |
| Mastery, scheduling, readiness, risk | `services/learning_core.py`, `scheduler.py`, `risk_service.py`, `decision_engine.py` |
| AI providers and fallback | `services/ai_service.py`, `ai_question_service.py`, `check_ai.py` |
| Questions, grading | `services/question_engine.py`, `fuzzy_grader.py`, `rubric_grader.py` |
| Pilot tooling, privacy | `routes/pilot.py`, `services/pilot_service.py`, `routes/privacy.py` |
| Payments (M-Pesa) | `services/daraja_service.py`, `routes/payments.py` |
| Frontend login / auth state | `frontend/src/pages/Login.jsx`, `context/AuthContext.jsx`, `api/client.js` |
| Logo / pulse animation | `components/StudyPulseLogo.jsx`, `launchSplash.js`, `PulseLoader.jsx` |
| Tests | `backend/tests/` (630), `frontend/src/test/` (223). Run ONE file: `pytest tests/<file>.py -q` |

Ignore when searching: `.hypothesis/`, `node_modules/`, `*.docx` (read only if asked).

## Change log
- 2026-12-18: super admin email normalised at seed and repaired at startup (`init_db.py`); reset script normalises email and prints it; 2 regression tests added to `tests/test_superadmin_bootstrap.py` (15 pass).

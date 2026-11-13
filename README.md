# StudyPulse — Adaptive Study & Revision Assessment Planner

A full-stack web application that turns a student's own PDF notes into an
adaptive revision programme: automatic question generation, fuzzy-graded
quizzes, and a self-adjusting study timetable — plus a complete
Administrator and invincible Super Administrator management layer.

Built with **React (Vite)** on the frontend and **Python Flask +
PostgreSQL** on the backend. See `REPORT.docx` for a full explanation of
every module, the fuzzy-logic engines, and suggested future enhancements.

---

## Quick Start (Docker — recommended, zero manual setup)

This is the "just run it" path: PostgreSQL, the Flask API, and the React
frontend all start together, fully configured.

**Requirements:** Docker Desktop (or Docker Engine + Docker Compose) installed.

### Step 1 — Create your `.env` file

Docker Compose automatically reads a file named **`.env`** sitting in the
**same folder as `docker-compose.yml`** (the project root) and uses it to
fill in the secrets referenced inside `docker-compose.yml`. This is a
different file from `backend/.env.example` — that one is only used if you
run the Flask app directly without Docker (see Manual Setup below).

```bash
# From the project root (this folder):
cp .env.example .env          # Mac/Linux
copy .env.example .env        # Windows Command Prompt
Copy-Item .env.example .env   # Windows PowerShell
```

Then open the new `.env` file and fill in `SECRET_KEY` and `JWT_SECRET_KEY`
(everything else can be left as-is for local/demo use). Generate two
**different** random values, one for each:

```powershell
# Windows PowerShell (you already have Python installed):
python -c "import secrets; print(secrets.token_hex(32))"
```

```bash
# Mac/Linux:
openssl rand -hex 32
```

Run that command twice (it gives a different result each time) and paste
one result after `SECRET_KEY=` and the other after `JWT_SECRET_KEY=` in
your `.env` file. Full details and more options (including a no-install
browser method) are in the comments at the bottom of `.env.example` itself.

### Step 2 — Start everything

```bash
docker compose up --build
```

Wait for the logs to show the backend is healthy, then open:

- **Frontend (app):** http://localhost:5173
- **Backend API:** http://localhost:5000/api/health

The database schema and the protected **Super Administrator** account are
created automatically on first boot (see `backend/init_db.py`).

### Default Super Administrator login

| Field | Value |
|---|---|
| Email | `<SUPERADMIN_EMAIL>` |
| Password | `<SUPERADMIN_PASSWORD_SET_IN_DEPLOYMENT>` |

This account is **invincible**: it can never be deleted, deactivated, or
demoted by anyone — not even by itself — through any API route. Change the
password after first login via Profile settings, or override
`SUPERADMIN_EMAIL` / `SUPERADMIN_PASSWORD` in `docker-compose.yml` (or a
`.env` file) **before the first run** if you want different bootstrap
credentials.

**If you missed that window** (ran `docker compose up` before finishing
`.env`, or just forgot the password): `init_db.py` only ever creates this
account once and never updates it on later runs, so editing `.env`
afterwards has no effect - you'll see `[init_db] Protected Super
Administrator already exists: <email>` in the logs instead of a new
account being created. `init_db.py` also refuses outright to seed the
account if `SUPERADMIN_PASSWORD` is still `.env.example`'s placeholder
value, specifically to stop that value ever becoming a real, silently-set
password. To recover without wiping the database, use the reset script:

```bash
docker compose exec backend python reset_superadmin_password.py "YourNewStrongPassword123!"
```

This updates only the single existing protected account (it never creates
one - use `init_db.py`/a fresh database for that) and immediately logs out
every existing session for it.

To stop everything: `docker compose down` (add `-v` to also wipe the
database volume, which does let `init_db.py` seed a fresh account with
whatever is currently in `.env`).

---

## Manual Setup (without Docker)

### 1. PostgreSQL

Install PostgreSQL 16 locally, then create the database and user:

```sql
CREATE USER study_planner WITH PASSWORD '<STRONG_DB_PASSWORD>';
CREATE DATABASE study_planner_db OWNER study_planner;
```

### 2. Backend

```bash
cd backend
python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # edit values as needed
export $(grep -v '^#' .env | xargs)   # or use python-dotenv / your OS's method
python init_db.py                # creates tables + protected Super Admin
python run.py                    # starts the API on http://localhost:5000
```

### 3. Frontend

```bash
cd frontend
npm install
cp .env.example .env             # VITE_API_URL=http://localhost:5000/api
npm run dev                      # http://localhost:5173
```

---

## New: Profile avatars, geo-restriction/VPN blocking, and system announcements

### Profile photos
Students, Administrators, and the Super Administrator can all upload a profile
photo from Profile & Settings. Photos are automatically centre-cropped to a
square and resized (like a WhatsApp avatar); anyone without a photo gets a
colour-coded initials avatar instead. Requires no configuration.

### Restricting access to Kenya / blocking VPNs
Disabled by default (`GEO_RESTRICTION_MODE=off`) so the app runs everywhere
out-of-the-box. To turn it on, set in `backend/.env`:

- `GEO_RESTRICTION_MODE=cloudflare` — **recommended for real deployments.**
  Put the site behind Cloudflare (free tier is enough) and configure a
  Cloudflare Firewall Rule to block non-Kenya traffic and challenge known
  VPN/proxy IPs there; this mode just trusts Cloudflare's `CF-IPCountry`
  header as a backstop.
- `GEO_RESTRICTION_MODE=api` — a self-hosted fallback that looks up each IP's
  country via a free geo-IP API. Fine for a pilot; the free tier is
  rate-limited, so don't rely on it at real scale.
- Add your own IP to `GEO_BYPASS_IPS` so you're never locked out while testing.
- VPN/proxy detection (`VPN_CHECK_ENABLED=true` + `VPN_CHECK_API_KEY=...`)
  requires a paid provider (IPQualityScore by default) — there's no reliable
  free option, so it's off unless you provide a key.

See `app/services/geo_restriction.py` for full details and trade-offs.

### System-wide announcements (maintenance / downtime notices)
Administrators and the Super Administrator have a new **Announcements**
screen where they can publish a banner shown to every logged-in user
(e.g. "Scheduled maintenance tonight 11pm–1am" or "Experiencing intermittent
downtime, investigating"). Each announcement also lands in every user's
personal Notification Centre, has an Info/Warning/Critical severity level,
and can either auto-expire at a set time or be manually taken down.

---

## Production infrastructure & advanced question generation (latest round)

**Question generation & grading — more accurate, more question types:**
- Fixed a definition-regex over-matching bug and a PDF sentence-merge bug
  found during testing (see tests/test_question_engine.py for the
  regression tests).
- Two new question types: **scenario** (from "if X, Y" / "X leads to Y"
  causal sentences) and **list** (from enumerated "the four stages
  include..." sentences), on top of definition/explanation/recall.
- **Comparison** questions from sentences like "TCP is more reliable than UDP".
- Simple pronoun resolution recovers otherwise-discarded explanation
  candidates like "It is used to...".
- Grading: added a real Porter stemmer (process/processing/processed now
  match), negation detection, and a hand-authored antonym dictionary that
  catches semantically "backwards" answers (e.g. "increases" where the
  correct answer says "reduces") that plain word-overlap missed entirely.
- Multi-item partial credit for list-style answers.
- PDF structural signals: bold terms in the source PDF boost a candidate
  question's quality score, and real tables extracted from the PDF are
  turned directly into additional questions.
- A third PDF-extraction fallback tier (pdfminer.six) alongside the
  existing pdfplumber → pypdf chain.

**Super Administrator additions:**
- **Monitor** page: live API endpoint stats, storage/disk usage, server
  CPU/memory (via psutil), and an "active users right now" list with a
  per-user activity timer.
- **Maintenance mode**: a read-only/full kill-switch (see the note in
  `app/services/maintenance.py` on why this is an application-level
  maintenance switch rather than literally powering off PostgreSQL — the
  panel to turn it back on would otherwise lock itself out), plus
  independent feature kill-switches (pause registration / document uploads /
  quiz-taking individually).
- **IP ban list** management, independent of the geo-restriction rules.
- **Force Logout**: instantly invalidate every session token a specific
  user currently holds.

**Production infrastructure:**
- **M-Pesa (Daraja) payments** — a full STK Push integration (see
  `app/services/daraja_service.py`, `app/routes/payments.py`): students
  can subscribe to a plan and pay via M-Pesa, with the async callback and
  a fallback status-query path for reconciliation.
- **Object/media storage abstraction** (`app/services/media_service.py`)
  supporting local disk (default), Cloudinary, or any S3-compatible
  provider — used for both academic document uploads and avatars.
- **Background task queue** (Celery): PDF text extraction and question
  generation now go through a task that runs synchronously in-process by
  default (zero extra setup) or on a real background worker once
  `CELERY_BROKER_URL` points at Redis — see `celery_worker.py`.
- **Error tracking** (Sentry) and structured logging, both optional and
  off by default.
- **Automated tests** (`backend/tests/`, run with `pytest`) covering the
  fuzzy grading/scheduling logic and the authorization/invincibility
  boundaries.
- **CI/CD** (`.github/workflows/ci.yml`) running the test suite and a
  frontend build check on every push, plus Dependabot for automated
  dependency updates.
- Editable Terms of Service / Privacy Policy templates in `docs/legal/`.

See `STUDYPULSE_PRODUCTION_GUIDE.docx` for the full walkthrough of all of the
above, the manual setup steps and sign-up links for every external
service, and a list of free hosting options to try this on before paying
for anything.

## Latest fixes & features

1. **Password reset emails not arriving** — switched to Brevo as the
   recommended email provider (`EMAIL_PROVIDER=brevo_api`). Most cloud
   hosts block outbound SMTP ports, which is the usual silent cause of
   "the reset email never comes" — Brevo's API runs over HTTPS instead, so
   it isn't affected. See `app/services/mail_service.py`.
2. **More accurate, more varied question generation & grading** — added a
   fifth question type, **scenario questions**, generated from
   conditional/causal sentences ("If X, Y" / "X leads to/causes Y") in
   addition to definition, explanation, and recall. Also fixed a grading
   gap where a numeric answer ("4") and its word form ("four") were scored
   as different answers — they're now recognised as equivalent. See
   `app/services/question_engine.py` and `app/services/text_similarity.py`.
3. **Notifications not clearing** — "Clear All" previously only marked
   notifications as read, so they stayed in the list (dimmed), and the
   sidebar's unread badge only updated on its own 30-second poll rather
   than in sync with the Notification Centre. Both are fixed: clearing now
   actually deletes the notifications, individual ones can be dismissed,
   and a shared `NotificationContext` keeps the badge and the list in
   sync instantly.
4. **Edit button on semesters** — the backend already supported editing;
   the frontend now has an Edit modal alongside Delete (disabled for
   semesters the system has already marked "Closed").
5. **Dark mode** — a toggle in the sidebar (and remembered across visits)
   switches the whole app between light and dark themes.
6. **System Health page** (Admin / Super Administrator) — database
   connectivity and latency, process uptime, storage usage, whether email
   is actually configured, current security settings, and the most recent
   administrative actions, all in one screen.

## Security features included

- Bcrypt password hashing (never plaintext, never logged).
- JWT session tokens carried in HttpOnly browser cookies; a separate CSRF token protects cookie-authenticated state changes.
- Per-account lockout after 5 failed logins (5-minute cooldown).
- **Flask-Limiter** IP-based rate limiting on login, registration, and
  password-reset endpoints to blunt brute-force/bot traffic independently
  of the per-account lockout.
- Optional geo-restriction (Kenya-only) and VPN/proxy blocking — see above.
- Role-based access control on every admin/superadmin route.
- Per-user data isolation (a student can never query another student's data).
- Parameterised queries throughout (SQLAlchemy ORM) — no raw SQL string
  concatenation, so no SQL injection surface.
- The Super Administrator account is structurally invincible: no API route
  in the codebase is capable of setting `is_protected = True`, and every
  mutating admin/superadmin route calls a single guard
  (`app/services/superadmin_guard.py`) before touching any user record.

## Email

Password-reset emails and Administrator notifications require a configured
transactional email provider. Reset tokens are never returned in API
responses in any environment — the only way to obtain one is via the
emailed reset link.

## Project structure

```
├── docker-compose.yml
├── backend/                 Flask REST API
│   ├── app/
│   │   ├── models.py         SQLAlchemy models (14 tables + audit log/settings)
│   │   ├── routes/           One blueprint per feature module
│   │   ├── services/         Fuzzy logic, question engine, scheduler, mail,
│   │   │                     PDF, reports, avatars, geo-restriction
│   │   └── utils/             Auth helpers, validators
│   ├── init_db.py            Bootstraps tables + protected Super Admin
│   └── requirements.txt
├── frontend/                 React (Vite) single-page application
│   └── src/
│       ├── pages/student/    Student-facing screens
│       ├── pages/admin/      Administrator screens (incl. Announcements)
│       ├── pages/superadmin/ Super Administrator screens
│       └── components/       Shared UI (layout, avatar, announcement banner)
└── REPORT.docx                Full explanation of the codebase & fuzzy logic
```

See `REPORT.docx` for the complete write-up of every module, why the fuzzy
logic engines work the way they do, and a list of additional features
implemented (and suggested) beyond the original specification.

## StudyPulse 2.0 implementation

The current build also includes the complete pending feature set from the project handoff:

- Real study-session timer with server-recorded start/pause/resume/end/extend state, actual duration analytics, and a separate server-anchored quiz timer.
- Exact recurring availability windows, optional breaks, blackout periods, per-user maximum session length, automatic schedule regeneration, and exact clock-time timetable entries.
- PWA installability for phone/tablet/PC with an offline application shell and install prompt.
- Private question-bank summaries, minimum 10-question quizzes, configurable quiz length (up to 50), rule-based multiple-choice augmentation and fuzzy difficulty adaptation.
- Expanded academic-document uploads: PDF, DOC, DOCX, PPT, PPTX and TXT, with section detection and session-specific material allocation.
- Rule-based session key-point summaries immediately before quiz access; this feature is deliberately not presented as LLM/AI-generated.
- Super Administrator subscription/plan/discount/free-access management.
- Expanded relevant in-app notifications, including upload completion, session reminders/missed sessions, account and subscription events.
- Student issue reporting with optional screenshots plus an Admin/Super Admin review queue.
- Freemium entitlement checks for premium uploads, reports and enhanced quiz modes.
- Separate floating Study Assistant and StudyPulse Support chatbot interfaces, plus a persistent accessibility customization panel. The current handoff explicitly keeps real LLM/AI chatbot and AI-guided issue triage out of scope.
- Complete visual rebrand to **StudyPulse**, including the public landing page, responsive dashboard experience, StudyPulse SVG icon/wordmark, sidebar collapse, mobile navigation, animated transitions, modern forms/cards/toasts and accessibility modes.


## Security hardening

See `SECURITY_HARDENING.md` for the production security model, required environment variables, deployment controls, and penetration-test scope.

## Transactional email / email verification (production)

Public student registration requires email verification before login. OTPs are
6 digits, hashed at rest, short-lived, single-use, rate-limited and never
returned by the API or placed in URLs/browser storage. Important in-app events
are mirrored to a durable transactional email outbox and retried by Celery.
Optional communication categories can be controlled from Profile & Settings;
security, verification, password-reset, payment and mandatory account emails
cannot be disabled.

For production, configure either **Brevo HTTPS API (recommended)** or an SMTP
relay. HTTPS API delivery is generally simpler on cloud hosts because it avoids
SMTP egress restrictions:

```text
EMAIL_PROVIDER=brevo_api
EMAIL_REQUIRED_IN_PRODUCTION=true
BREVO_API_KEY=<your-brevo-api-key>
BREVO_SENDER_EMAIL=<verified-sender@your-domain>
BREVO_SENDER_NAME=StudyPulse
EMAIL_OTP_TTL_MINUTES=10
EMAIL_OTP_RESEND_COOLDOWN_SECONDS=60
EMAIL_OTP_MAX_ATTEMPTS=5
EMAIL_MAX_ATTEMPTS=6
```

If using SMTP instead, set `EMAIL_PROVIDER=smtp` plus `MAIL_SERVER`,
`MAIL_PORT`, `MAIL_USERNAME`, `MAIL_PASSWORD`, and `MAIL_DEFAULT_SENDER`.
The production configuration validator intentionally fails fast if the chosen
transactional email provider is not configured, rather than allowing a live
application to create accounts that can never be verified.

When Redis/Celery is enabled, the worker also runs Celery Beat (`--beat`) to
sweep the durable email outbox every minute. Keep the worker and backend on the
same image/version and give both the same environment variables and database,
Redis and object-storage configuration.

# StudyPulse — Production Email Verification & Communications

This build implements the email-verification and transactional-communication
requirements without introducing a new runtime dependency.

## What is implemented

- Public registration creates users as `email_verified=false`.
- Six-digit OTP verification with:
  - cryptographic randomness
  - SHA-256 hash at rest
  - 10-minute default expiry
  - single-use invalidation
  - resend invalidation
  - resend cooldown
  - per-challenge attempt limit
  - endpoint/IP rate limiting
  - no OTP in API responses, URLs, browser storage or logs
- Unverified users cannot log in and are rejected by the authenticated-request
  guard even if an old/externally issued token exists.
- Dedicated `/verify-email` UI with resend support.
- Durable `email_outbox` table with event idempotency, delivery status,
  attempt count, retry timestamps and error tracking.
- Celery task + embedded Beat sweeper for background email delivery/retries.
- Brevo HTTPS API support (recommended for cloud deployments) and SMTP fallback.
- Email preference controls for non-critical categories.
- Security/verification/password-reset/payment/mandatory account messages are
  not suppressible by user preferences.
- In-app notifications remain intact and important events are mirrored to email.
- Registration, semester changes, study-plan generation, study sessions,
  quiz unlock/completion, mastery drops, uploads, processing completion/failure,
  issue reports/status changes, subscription/payment events and account-security
  events are wired into the communication layer where the corresponding
  application event exists.
- Admin notification email is restricted to active, authorized admin users
  whose own email address is verified.

## Production configuration

Recommended:

```text
FLASK_ENV=production
EMAIL_PROVIDER=brevo_api
EMAIL_REQUIRED_IN_PRODUCTION=true
BREVO_API_KEY=<secret>
BREVO_SENDER_EMAIL=<verified-sender@your-domain>
BREVO_SENDER_NAME=StudyPulse
EMAIL_OTP_TTL_MINUTES=10
EMAIL_OTP_RESEND_COOLDOWN_SECONDS=60
EMAIL_OTP_MAX_ATTEMPTS=5
EMAIL_MAX_ATTEMPTS=6
```

Or SMTP:

```text
EMAIL_PROVIDER=smtp
MAIL_SERVER=<smtp-host>
MAIL_PORT=587
MAIL_USE_TLS=true
MAIL_USERNAME=<smtp-user>
MAIL_PASSWORD=<smtp-secret>
MAIL_DEFAULT_SENDER=StudyPulse <verified-sender@your-domain>
```

Production startup intentionally fails fast if the selected email provider is
not configured. This is preferable to bringing a live application online that
can create accounts but cannot deliver the mandatory verification code.

## Deployment notes

The worker and backend must use the same:

- `DATABASE_URL` / PostgreSQL credentials
- `CELERY_BROKER_URL`
- `CELERY_RESULT_BACKEND`
- email provider variables
- object-storage configuration
- application secrets

The Docker worker command now runs Celery Beat alongside the worker so pending
email outbox records are retried automatically. No additional scheduler service
is required for the default Docker deployment.

## Important security properties

The database contains only OTP hashes, never the OTP itself. Verification
confirmation emails contain no authentication token. Password-reset links
remain short-lived and single-use through the existing hashed reset-token flow.
Emails never contain passwords, JWTs, administrative credentials, hidden quiz
questions or quiz answers before the permitted quiz stage.

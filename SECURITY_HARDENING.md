# StudyPulse Security Hardening

StudyPulse is now **security-hardened**, not "impenetrable". No internet-facing application can honestly guarantee Fort-Knox-level immunity; security is a continuous process involving secure code, configuration, infrastructure, monitoring, dependency patching, backups and independent penetration testing.

## Security changes in this build

- Removed hard-coded Superadmin credentials and production secret fallbacks.
- Production startup fails closed when critical secrets/configuration are missing.
- Browser JWT authentication moved to an HttpOnly, Secure-capable cookie.
- Added double-submit CSRF protection for cookie-authenticated state-changing requests.
- Logout and password changes invalidate existing token versions.
- Password-reset tokens are stored as SHA-256 hashes and are never returned by any API response.
- Added security response headers including CSP, HSTS in production, frame protection and MIME sniffing protection.
- Explicit proxy trust configuration; client-controlled `X-Forwarded-For` is not blindly trusted by `access_control.py` or `geo_restriction.py` (both only honor it once `TRUST_PROXY_HOPS > 0` is explicitly set, and both take the correct trusted hop rather than the client-supplied left-most entry).
- User-supplied text (display name, issue-report fields) is HTML-escaped before being embedded in any outbound HTML email, closing an earlier gap in the issue-report admin alert.
- Production rate limiting requires shared Redis rather than process memory.
- Academic uploads now receive extension, size, signature, text/binary and Office ZIP safety validation.
- Legacy Office files are signature-checked before external parsing.
- Issue screenshots are validated and re-encoded before storage.
- Private S3/Cloudinary academic assets use private storage and signed retrieval paths.
- Report downloads are constrained to the report storage directory.
- Quiz attempts now bind to an immutable question ID set; students cannot substitute arbitrary topic questions during submission.
- Admin/student ownership checks remain enforced server-side.
- Docker backend runs as a non-root user and PostgreSQL/Redis are not exposed to the host by default.

## Production requirements

Set unique secrets for every environment:

- `SECRET_KEY` — at least 32 random characters.
- `JWT_SECRET_KEY` — a different random value, at least 32 characters.
- `SUPERADMIN_PASSWORD` — unique, long, never committed to source control.
- `POSTGRES_PASSWORD` — unique strong database password.
- `FRONTEND_URL` and `CORS_ORIGINS` — explicit HTTPS origins.
- `TRUSTED_HOSTS` — only the backend hostnames you actually use.
- `TRUST_PROXY_HOPS` — set only to the number of trusted reverse proxies in front of the app.
- `RATELIMIT_STORAGE_URI` — Redis in production.
- `SESSION_COOKIE_SECURE=true` in production.
- Configure a real transactional email provider for password resets.
- Prefer private object storage for academic uploads.
- Put the application behind HTTPS and a properly configured reverse proxy/WAF.

## Deployment hygiene

1. Rotate any credential that was ever present in an older repository, screenshot, archive or deployment.
2. Do not put `.env` files in Git.
3. Do not paste production secrets into issue trackers or chat.
4. Keep Python, Node, database, Redis and document-parser dependencies patched.
5. Run the test suite and frontend build in CI before deployment.
6. Run an authenticated and unauthenticated penetration test before accepting real student/payment traffic.
7. Test authorization with two separate student accounts for every resource type.
8. Back up the database and verify that restoration works.
9. Monitor authentication failures, privilege changes, payment events, upload failures and administrative actions.
10. Review logs for secrets and personal data before shipping them to a third-party logging provider.

## Recommended pentest scope

At minimum test:

- Authentication, session fixation, JWT theft/replay and logout.
- CSRF and CORS.
- IDOR/BOLA across users, semesters, units, topics, documents, schedules, quizzes, reports and issues.
- Privilege escalation between student/admin/superadmin roles.
- File upload bypasses, polyglots, oversized files, malformed PDFs/Office files and ZIP bombs.
- XSS in names, filenames, notifications, announcements, issue reports and admin notes.
- SQL injection and ORM boundary tests.
- Rate-limit bypass and credential stuffing.
- Password reset abuse and token replay.
- Payment callback authenticity and replay protection.
- SSRF/outbound-request abuse in integrations.
- Container and dependency vulnerabilities.
- Sensitive-data exposure through errors, logs, backups and object storage.

## Important

Security hardening reduces attack surface; it does not make a system invulnerable. Before production launch, commission an independent penetration test and remediate its findings. Keep the test report and remediation evidence as part of the StudyPulse release process.

## Email verification and transactional communications

Public registration is email-verified before login. Verification challenges
are short-lived, single-use, hashed, rate-limited and never exposed through API
responses, URLs, browser storage or logs. Transactional events use a durable,
idempotent email outbox and Celery retry/sweep processing. Production requires
a configured Brevo API or SMTP provider so verification cannot silently fail.

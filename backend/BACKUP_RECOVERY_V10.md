# StudyPulse V10 — Backup & Recovery

V10 adds a checkpointed document-processing pipeline and durable recovery artifacts.

## Document pipeline

`UPLOADED → ORIGINAL_BACKED_UP → EXTRACTED → STRUCTURED → QUESTIONS_GENERATED → QUESTIONS_PERSISTED → COMPLETED`

Each boundary is committed to `document_processing_jobs`. A worker crash resumes from the last committed stage.

## Artifacts

Each document can have content-hashed snapshots for:

- original uploaded bytes
- extracted text
- structured extraction
- generated question candidates
- persisted question-bank snapshot

Artifacts are written to `BACKUP_FOLDER`. If `BACKUP_S3_BUCKET` is configured, an off-site S3-compatible copy is also written.

## Database backups

`python backup_database.py` creates a gzip-compressed `pg_dump` and optionally uploads it to `BACKUP_S3_BUCKET`.

The compose stack includes a small daily backup service. In production, use a managed scheduled job if the hosting platform provides one, and enable an off-site bucket.

## Recovery

Administrators can inspect a document's processing state at:

`GET /api/admin/content/uploads/<upload_id>/processing`

and queue recovery with:

`POST /api/admin/content/uploads/<upload_id>/retry`

Original documents are snapshotted before the asynchronous processing task starts. The task also repeats the backup idempotently as a safety net.

## Production recommendations

1. Use S3/R2/B2/Spaces for primary document storage.
2. Use a separate bucket/prefix for backups.
3. Keep database backups outside the database host/container.
4. Test a full restore at least monthly.
5. Monitor failed/dead document jobs and backup verification failures.
6. Keep backup credentials separate from application credentials where possible.
7. Do not expose backup object URLs publicly.

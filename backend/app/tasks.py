import logging
import os
import tempfile
from datetime import datetime
from app.utils.time_utils import utcnow

from app.extensions import celery, db

logger = logging.getLogger(__name__)

STAGES = [
    "UPLOADED", "ORIGINAL_BACKED_UP", "EXTRACTED", "STRUCTURED",
    "QUESTIONS_GENERATED", "QUESTIONS_PERSISTED", "COMPLETED",
]


def _job(upload_id):
    from app.models import DocumentProcessingJob
    job = DocumentProcessingJob.query.filter_by(document_id=upload_id).first()
    if not job:
        job = DocumentProcessingJob(document_id=upload_id, stage="UPLOADED", status="pending", attempt_count=0, checkpoint={})
        db.session.add(job)
        db.session.commit()
    return job


def _checkpoint(job, stage, **values):
    job.stage = stage
    job.status = "running"
    job.heartbeat_at = utcnow()
    job.checkpoint = {**(job.checkpoint or {}), **values, "stage": stage, "updated_at": utcnow().isoformat()}
    db.session.commit()


def _failed(upload, job, exc):
    upload.status = "Failed"
    job.status = "failed"
    job.last_error = str(exc)[:4000]
    job.heartbeat_at = utcnow()
    db.session.commit()


def _generate_candidates(topic, upload_text, combined_text, structure, existing_questions, last_attempt=False):
    """Pick the question writer. With an AI provider configured the AI writes the questions (each one checked
    against the notes); otherwise, or when QUESTION_ENGINE=rules, the older rule-based generator is used."""
    from flask import current_app
    from app.services import ai_service
    from app.services.question_engine import generate_questions
    from app.models import User
    semester = getattr(getattr(topic, "unit", None), "semester", None)
    owner = db.session.get(User, semester.user_id) if semester is not None else None
    if str(current_app.config.get("QUESTION_ENGINE", "ai")).lower() == "ai" and ai_service.enabled() and not ai_service.user_opted_out(owner):
        from app.services.ai_question_service import AIGenerationError, generate_ai_questions
        headings = [str(h.get("title", "")) for h in (structure.get("headings") or []) if h.get("title")]
        try:
            # Only this upload's text: asking the AI again about older uploads would waste the AI quota.
            candidates, stats = generate_ai_questions(
                upload_text, topic.topic_name, topic.unit.unit_name if topic.unit else "",
                existing_keys=existing_questions, headings=headings)
            return candidates, "ai", stats
        except AIGenerationError:
            # Normally an AI failure is retried later (better questions). On the LAST attempt the student gets the
            # rule-based questions instead of a failed upload.
            if not (current_app.config.get("QUESTION_FALLBACK_TO_RULES") or last_attempt):
                raise
            logger.warning("[tasks] AI question generation failed; using the rule-based generator (%s).",
                           "configured" if current_app.config.get("QUESTION_FALLBACK_TO_RULES") else "last attempt")
    candidates = generate_questions(combined_text, existing_question_texts=existing_questions,
                                    bold_terms=structure.get("bold_terms"), tables=structure.get("tables"))
    return candidates, "rules", {}


@celery.task(name="process_pdf_upload", bind=True, max_retries=4, soft_time_limit=300, time_limit=360)
def process_pdf_upload_task(self, upload_id: int):
    """Checkpointed, resumable document pipeline.

    Every expensive boundary is persisted before the next stage begins. A
    worker crash therefore resumes from the last durable stage rather than
    redoing the whole extraction/question-generation pipeline.
    """
    from app.models import DocumentUpload, ExtractedContent, Question, Topic, NoteSection
    from app.feature_models import SourceFragment, AIReviewItem, ContentArtifact, ContentChunk, ProvenanceRecord, QuestionProvenance, ResourceQuality, Concept, ConceptEdge
    from app.services.media_service import read_pdf_bytes
    from app.services.pdf_service import has_extractable_text, detect_heading_sections
    from app.services import sandbox
    # Opening an uploaded file happens in an isolated, resource-limited process; it never runs inside the web server.
    if sandbox.enabled():
        extract_document_text, extract_structure = sandbox.extract_document_text, sandbox.extract_structure
    else:
        from app.services.pdf_service import extract_document_text, extract_structure
    from app.services.question_engine import generate_questions, _dedup_key
    from app.services.backup_service import backup_original_document, snapshot_text, snapshot_json, latest_artifact, read_artifact
    from app.services.notifications import notify
    from app.services.email_service import send_event_email

    upload = db.session.get(DocumentUpload, upload_id)
    if not upload:
        return {"message": "Upload no longer exists.", "questions_generated": 0}
    topic = db.session.get(Topic, upload.topic_id)
    if not topic:
        upload.status = "Failed"
        db.session.commit()
        return {"message": "Topic no longer exists.", "questions_generated": 0}

    job = _job(upload_id)
    job.attempt_count = (job.attempt_count or 0) + 1
    job.status = "running"
    job.started_at = job.started_at or utcnow()
    job.worker_id = getattr(self.request, "hostname", None)
    job.heartbeat_at = utcnow()
    db.session.commit()

    local_path = upload.stored_path
    temp_file = None
    try:
        # Stage 1: immutable original snapshot. Safe to repeat because the
        # backup service is content-hash/idempotent.
        if job.stage == "UPLOADED":
            backup_original_document(upload)
            _checkpoint(job, "ORIGINAL_BACKED_UP", original_backup=True)

        if job.stage == "ORIGINAL_BACKED_UP":
            if not os.path.exists(local_path):
                raw_bytes = read_pdf_bytes(upload.stored_path)
                ext = os.path.splitext(upload.file_name)[1].lower() or ".bin"
                temp_file = tempfile.NamedTemporaryFile(suffix=ext, delete=False)
                temp_file.write(raw_bytes)
                temp_file.close()
                local_path = temp_file.name
            text = extract_document_text(local_path)
            if not has_extractable_text(text):
                raise ValueError("This document contains no usable extractable text.")
            existing = ExtractedContent.query.filter_by(pdf_id=upload.id).first()
            if existing:
                existing.raw_text = text
                existing.processed_at = utcnow()
            else:
                db.session.add(ExtractedContent(pdf_id=upload.id, raw_text=text))
            db.session.commit()
            snapshot_text(upload.id, "extracted_text", text, {"file_name": upload.file_name, "characters": len(text)})
            _checkpoint(job, "EXTRACTED", text_characters=len(text))

        # Reload path if the previous process was restarted and the file was
        # remote. The extraction snapshot is already durable, so this stage
        # never needs to re-extract unless it was not committed.
        if job.stage == "EXTRACTED":
            text = (ExtractedContent.query.filter_by(pdf_id=upload.id).first()).raw_text
            structure_artifact = latest_artifact(upload.id, "structure")
            if structure_artifact:
                import json
                structure = json.loads(read_artifact(structure_artifact).decode("utf-8"))
            else:
                structure = extract_structure(local_path) if os.path.exists(local_path) else {}
                if not structure.get("headings"):
                    structure["headings"] = detect_heading_sections(text)
                snapshot_json(upload.id, "structure", structure, {"file_name": upload.file_name})
            NoteSection.query.filter_by(pdf_upload_id=upload.id).delete()
            headings = sorted(structure.get("headings") or [], key=lambda h: h.get("heading_offset", h.get("start_offset", 0)))
            for idx, h in enumerate(headings):
                start = max(0, int(h.get("start_offset", 0)))
                end = max(start, int(h.get("end_offset", len(text))))
                if end <= start:
                    continue
                db.session.add(NoteSection(pdf_upload_id=upload.id, title=h.get("title", "Study material")[:255], start_offset=start, end_offset=min(end, len(text)), order_index=idx, page_number=h.get("page_number")))
            if not headings:
                db.session.add(NoteSection(pdf_upload_id=upload.id, title="Study material", start_offset=0, end_offset=len(text), order_index=0, page_number=None))
            db.session.commit()
            SourceFragment.query.filter_by(document_id=upload.id).delete()
            fragments=[]
            for sec in NoteSection.query.filter_by(pdf_upload_id=upload.id).order_by(NoteSection.order_index.asc()).all():
                sec_text=text[sec.start_offset:sec.end_offset]
                cursor=0; ordinal=0
                for para_idx, para in enumerate([x.strip() for x in sec_text.split("\n\n") if x.strip()]):
                    pos=sec_text.find(para,cursor)
                    if pos < 0: continue
                    start=sec.start_offset+pos; end=start+len(para); cursor=pos+len(para)
                    import hashlib
                    fragments.append(SourceFragment(document_id=upload.id,section_id=sec.id,ordinal=ordinal,start_offset=start,end_offset=end,page_number=sec.page_number,paragraph_index=para_idx,text_hash=hashlib.sha256(para.encode('utf-8')).hexdigest(),text=para[:20000])); ordinal+=1
            if fragments: db.session.add_all(fragments)
            artifact = ContentArtifact.query.filter_by(document_upload_id=upload.id).order_by(ContentArtifact.id.asc()).first()
            # V13 knowledge graph: headings become evidence-backed concept nodes.
            # They are deliberately marked as derived/low-confidence until a
            # stronger objective/prerequisite signal is available.
            sections_for_graph = NoteSection.query.filter_by(pdf_upload_id=upload.id).order_by(NoteSection.order_index.asc()).all()
            prior_concept = None
            for sec in sections_for_graph:
                key = f"section:{upload.id}:{sec.id}"
                concept = Concept.query.filter_by(topic_id=topic.id, concept_key=key).first()
                if not concept:
                    concept = Concept(topic_id=topic.id, concept_key=key, title=sec.title, importance=0.5)
                    db.session.add(concept); db.session.flush()
                if prior_concept and prior_concept.id != concept.id:
                    exists = ConceptEdge.query.filter_by(from_concept_id=prior_concept.id, to_concept_id=concept.id, relation="follows").first()
                    if not exists:
                        db.session.add(ConceptEdge(from_concept_id=prior_concept.id, to_concept_id=concept.id, relation="follows", weight=0.5, confidence=0.45))
                prior_concept = concept
            db.session.flush()
            try:   # TCCL: connect this document's concepts to related concepts in the student's other units
                from app.services.v13_engine import link_user_concepts
                link_user_concepts(topic.unit.semester.user_id, commit=False)
            except Exception:
                import logging
                logging.getLogger(__name__).exception("cross-unit concept linking failed (non-fatal)")
            if artifact:
                ContentChunk.query.filter_by(artifact_id=artifact.id).delete()
                chunks = []
                for frag in fragments:
                    chunks.append(ContentChunk(artifact_id=artifact.id, page_number=frag.page_number, section=next((s.title for s in NoteSection.query.filter_by(id=frag.section_id).all()), None), paragraph_index=frag.paragraph_index, content=frag.text, content_hash=frag.text_hash, extraction_method="text", extraction_confidence=0.95))
                if chunks: db.session.add_all(chunks)
                artifact.status = "DERIVED"
                artifact.metadata_json = {**(artifact.metadata_json or {}), "structured": True, "source_fragments": len(fragments), "content_chunks": len(chunks)}
                rq = ResourceQuality.query.filter_by(artifact_id=artifact.id).first()
                if not rq: rq = ResourceQuality(artifact_id=artifact.id); db.session.add(rq)
                rq.extraction_quality = 0.95 if text else 0.0
                rq.coverage_score = min(1.0, len(fragments) / max(1, len(NoteSection.query.filter_by(pdf_upload_id=upload.id).all())))
                rq.citation_quality = 1.0
                rq.quality_score = round((rq.extraction_quality + rq.coverage_score + rq.citation_quality) / 3, 3)
                rq.evidence = {"fragment_count": len(fragments), "preserved_original": True}
            db.session.commit()
            _checkpoint(job, "STRUCTURED", structure_saved=True, source_fragments=len(fragments))

        if job.stage == "STRUCTURED":
            text = ExtractedContent.query.filter_by(pdf_id=upload.id).first().raw_text
            structure_artifact = latest_artifact(upload.id, "structure")
            if structure_artifact:
                import json
                structure = json.loads(read_artifact(structure_artifact).decode("utf-8"))
            else:
                structure = extract_structure(local_path) if os.path.exists(local_path) else {}
                if not structure.get("headings"):
                    structure["headings"] = detect_heading_sections(text)
            combined_text = "\n".join(ec.raw_text for ec in ExtractedContent.query.join(DocumentUpload).filter(DocumentUpload.topic_id == topic.id).all())
            existing_questions = [_dedup_key(q.question_text, q.correct_answer) for q in topic.questions]
            new_questions, engine_used, gen_stats = _generate_candidates(topic, text, combined_text, structure, existing_questions,
                                                                         last_attempt=(job.attempt_count or 0) >= 5)
            snapshot_json(upload.id, "question_candidates", new_questions, {"count": len(new_questions), "engine": engine_used})
            _checkpoint(job, "QUESTIONS_GENERATED", question_count=len(new_questions), question_engine=engine_used, generation=gen_stats)

        if job.stage == "QUESTIONS_GENERATED":
            # Read the durable candidate snapshot instead of regenerating it.
            from app.services.backup_service import DocumentBackupArtifact, verify_artifact
            artifact = DocumentBackupArtifact.query.filter_by(document_id=upload.id, artifact_type="question_candidates").order_by(DocumentBackupArtifact.version.desc()).first()
            import json
            if artifact and artifact.storage_reference.startswith("s3://"):
                bucket, key = artifact.storage_reference[5:].split("/", 1)
                from app.services.backup_service import _s3_client
                raw = _s3_client().get_object(Bucket=bucket, Key=key)["Body"].read()
            elif artifact:
                with open(artifact.storage_reference, "rb") as f:
                    raw = f.read()
            else:
                raw = b"[]"
            candidates = json.loads(raw.decode("utf-8"))
            inserted = []
            for q in candidates:
                row = Question(topic_id=topic.id, question_text=q["question_text"], question_type=q["question_type"], correct_answer=q["correct_answer"], options=q.get("options"), difficulty_level=q.get("difficulty_level", "Medium"), quality_score=q["quality_score"], source_hash=q["source_hash"], source_excerpt=q.get("source_excerpt"), validation_score=(q.get("validation") or {}).get("overall_score", q["quality_score"]), validation_status="validated", bloom_level=(q.get("validation") or {}).get("bloom_level"), validation_issues=(q.get("validation") or {}).get("issues", []))
                db.session.add(row)
                inserted.append(row)
            db.session.flush()
            artifact = ContentArtifact.query.filter_by(document_upload_id=upload.id).order_by(ContentArtifact.id.asc()).first()
            if artifact:
                for q, cand in zip(inserted, candidates):
                    db.session.add(QuestionProvenance(question_id=q.id, provenance_type=("past_paper_derived" if artifact.artifact_type == "past_paper" else cand.get("provenance_type", "document_derived")), artifact_id=artifact.id, source_locator=upload.file_name, source_excerpt=q.source_excerpt, authenticity=("STUDENT_SUBMITTED" if artifact.artifact_type == "past_paper" else "DERIVED"), copyright_status="student_owned_or_unverified", permissions={"private": True}, confidence=float(q.validation_score or 0)))
            db.session.commit()
            snapshot_json(upload.id, "question_bank_snapshot", [q.as_dict() for q in inserted], {"count": len(inserted)})
            low=[q for q in inserted if float(q.validation_score or 0) < 0.72]
            for q in low[:100]:
                db.session.add(AIReviewItem(user_id=None, review_type="question_quality", target_type="question", target_id=q.id, severity="medium", reason="Generated question has low validation confidence and should be human-reviewed.", payload={"question_text":q.question_text,"validation_score":float(q.validation_score or 0),"source_excerpt":q.source_excerpt or ""}))
            if low: db.session.commit()
            _checkpoint(job, "QUESTIONS_PERSISTED", questions_persisted=len(candidates), low_confidence_questions=len(low))

        if job.stage == "QUESTIONS_PERSISTED":
            upload.status = "Completed"
            job.stage = "COMPLETED"
            job.status = "completed"
            job.completed_at = utcnow()
            job.heartbeat_at = utcnow()
            db.session.commit()
            user_id = topic.unit.semester.user_id
            user = db.session.get(__import__("app.models", fromlist=["User"]).User, user_id)
            count = int((job.checkpoint or {}).get("questions_persisted", 0))
            notify(user_id, f"'{upload.file_name}' has finished processing.", "upload_complete", email_event_key=f"upload-processing-complete-{upload.id}")
            if user:
                send_event_email(user, "upload_processing_complete", "Study material processed", f"Your study material '{upload.file_name}' has finished processing successfully.", event_key=f"upload-processing-complete-{upload.id}")
            if count:
                notify(user_id, f"{count} new questions are ready for '{topic.topic_name}'. Start a quiz when you're ready.", "quiz_unlock", email_event_key=f"questions-ready-{upload.id}")
                if user:
                    send_event_email(user, "questions_ready", "Your StudyPulse quiz is ready", f"{count} new questions have been generated from '{upload.file_name}'. Your questions remain protected until you start the quiz.", category="quiz_reminder", event_key=f"questions-ready-email-{upload.id}")
            return {"message": f"Notes processed. {count} new question(s) generated.", "questions_generated": count}

        return {"message": "Document processing resumed.", "questions_generated": 0}

    except Exception as exc:
        db.session.rollback()
        job = _job(upload_id)
        if getattr(exc, "permanent", False):
            # A wrong key/model/address cannot be fixed by retrying: stop now and say what to check.
            _failed(upload, job, exc)
            logger.error("[tasks] Processing stopped for upload %s (will not retry): %s", upload_id, exc)
            try:
                notify(topic.unit.semester.user_id, f"'{upload.file_name}' could not be processed because the AI service is not set up correctly. "
                       "Your document is saved. Please tell the site owner.", "upload_complete",
                       email_event_key=f"upload-failed-config:{upload_id}")
            except Exception:
                logger.exception("[tasks] failure notification failed for upload %s", upload_id)
            return {"message": "Processing stopped: the AI service is not set up correctly.", "questions_generated": 0}
        job.last_error = str(exc)[:4000]
        job.status = "retrying" if job.attempt_count < 5 else "failed"
        job.heartbeat_at = utcnow()
        if job.attempt_count >= 5:
            _failed(upload, job, exc)
            user_id = topic.unit.semester.user_id
            try:
                notify(user_id, f"Processing failed for '{upload.file_name}' after multiple attempts. Your original document is preserved for recovery.", "upload_complete", email_event_key=f"upload-processing-failed-{upload.id}")
            except Exception:
                logger.exception("[tasks] failure notification failed for upload %s", upload_id)
            return {"message": "Document processing failed after retries; original preserved.", "questions_generated": 0}
        db.session.commit()
        countdown = min(900, 30 * (2 ** max(0, job.attempt_count - 1)))
        logger.exception("[tasks] Processing failed for upload %s; retrying in %ss", upload_id, countdown)
        raise self.retry(exc=exc, countdown=countdown)
    finally:
        if temp_file is not None:
            try:
                os.remove(temp_file.name)
            except OSError:
                pass


@celery.task(name="reconcile_pending_payments")
def reconcile_pending_payments_task():
    """Ask Safaricom about STK pushes whose callback never arrived."""
    from app.services.payment_service import reconcile_pending_payments
    return reconcile_pending_payments()


@celery.task(name="expire_stale_pending_payments")
def expire_stale_pending_payments_task():
    from app.services.payment_service import expire_stale_pending
    return expire_stale_pending()


@celery.task(name="purge_unverified_accounts")
def purge_unverified_accounts_task(days=7):
    """Delete student accounts that never verified their email. Such accounts
    cannot log in, so they hold no data; removing them frees the email address
    and stops address squatting."""
    from datetime import timedelta
    from app.models import User, Role
    cutoff = utcnow() - timedelta(days=days)
    stale = User.query.filter(User.email_verified.is_(False), User.role == Role.STUDENT,
                              User.created_at < cutoff).all()
    count = len(stale)
    for user in stale:
        db.session.delete(user)
    from app.models import UserSession
    expired_sessions = UserSession.query.filter(UserSession.expires_at < utcnow() - timedelta(days=1)).delete(synchronize_session=False)
    db.session.commit()
    return {"purged": count, "expired_sessions_removed": expired_sessions}


@celery.task(name="process_session_reminders")
def process_session_reminders_task():
    """Send due study-session reminders and flag missed sessions for every student."""
    from app.services.session_reminders import process_all_pending
    return process_all_pending()


@celery.task(name="embed_new_fragments")
def embed_new_fragments_task(limit=200):
    """Embed notes passages that do not have a vector yet, so the first copilot question on
    new material is not slow. Does nothing unless an embeddings model is configured."""
    from app.feature_models import SourceFragment
    from app.services import semantic_service
    if not semantic_service.embeddings_enabled():
        return {"embedded": 0, "skipped": "embeddings not configured"}
    model = semantic_service.ai._cfg("AI_EMBEDDING_MODEL")
    todo = (SourceFragment.query.filter((SourceFragment.embedding.is_(None)) | (SourceFragment.embedding_model != model))
            .order_by(SourceFragment.id.desc()).limit(limit).all())
    ok = semantic_service.ensure_fragment_embeddings(todo, limit=limit)
    return {"embedded": len(todo) if ok else 0, "provider_ok": ok}

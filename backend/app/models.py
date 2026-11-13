"""
Database models for the StudyPulse Adaptive Study Planner and Revision Assessment
System. Schema is normalised to 3NF as documented in the SDS (Part II,
Section 11). Extra tables not in the original SDS (AuditLog) were added to
support the Super Administrator oversight requirements.
"""
from datetime import datetime, timedelta
from app.utils.time_utils import utcnow
from app.extensions import db


class Role:
    STUDENT = "student"
    ADMIN = "admin"
    SUPERADMIN = "superadmin"


class User(db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(150), nullable=False, unique=True, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default=Role.STUDENT)

    # Super Administrator protection: this flag can NEVER be set to True by
    # any API call - it is only set directly by the database bootstrap
    # script (init_db.py) for the single, designated Super Administrator
    # account. Every mutating admin/superadmin route must check this flag
    # (see app/services/superadmin_guard.py) and refuse to touch the record.
    is_protected = db.Column(db.Boolean, nullable=False, default=False)

    is_active = db.Column(db.Boolean, nullable=False, default=True)
    study_hours_per_day = db.Column(db.Numeric(4, 2), default=2.0)
    notifications_enabled = db.Column(db.Boolean, nullable=False, default=True)
    ai_processing_opt_out = db.Column(db.Boolean, nullable=False, default=False)  # True = never send this student's content to an external AI
    study_timer_enabled = db.Column(db.Boolean, nullable=False, default=True)
    max_study_session_minutes = db.Column(db.Integer, nullable=False, default=45)

    # Email verification is mandatory for public student registration. OTPs
    # are stored only as hashes in a short-lived challenge table below.
    email_verified = db.Column(db.Boolean, nullable=False, default=False, index=True)
    email_verified_at = db.Column(db.DateTime, nullable=True)
    # Optional communication preferences. Critical/security emails ignore
    # these flags; only non-critical categories are suppressible.
    email_study_reminders = db.Column(db.Boolean, nullable=False, default=True)
    email_quiz_reminders = db.Column(db.Boolean, nullable=False, default=True)
    email_promotional = db.Column(db.Boolean, nullable=False, default=False)
    email_product_announcements = db.Column(db.Boolean, nullable=False, default=True)
    email_progress_summaries = db.Column(db.Boolean, nullable=False, default=True)
    profile_picture = db.Column(db.String(255), nullable=True)

    failed_login_attempts = db.Column(db.Integer, nullable=False, default=0)
    locked_until = db.Column(db.DateTime, nullable=True)

    # Bumped by the Super Administrator to force-invalidate every JWT this
    # user currently holds (see app/utils/auth_utils.py) - since JWTs are
    # normally stateless and can't be revoked individually, this is the
    # mechanism that makes "log this user out everywhere right now" work.
    token_version = db.Column(db.Integer, nullable=False, default=0)

    # Cheap, throttled activity tracking for the Super Administrator
    # Monitor page ("active users" list) - see app/services/activity_tracker.py.
    last_seen = db.Column(db.DateTime, nullable=True)
    last_activity_path = db.Column(db.String(255), nullable=True)

    reset_token = db.Column(db.String(255), nullable=True)
    reset_token_expires = db.Column(db.DateTime, nullable=True)

    deactivation_requested_at = db.Column(db.DateTime, nullable=True)

    created_at = db.Column(db.DateTime, default=utcnow)
    last_login = db.Column(db.DateTime, nullable=True)

    semesters = db.relationship("Semester", backref="user", cascade="all, delete-orphan")
    notifications = db.relationship("Notification", backref="user", cascade="all, delete-orphan")
    report_logs = db.relationship("ReportLog", backref="user", cascade="all, delete-orphan")

    def to_dict(self):
        data = {
            "id": self.id,
            "name": self.name,
            "email": self.email,
            "role": self.role,
            "is_active": self.is_active,
            "is_protected": self.is_protected,
            "study_hours_per_day": float(self.study_hours_per_day) if self.study_hours_per_day is not None else None,
            "notifications_enabled": self.notifications_enabled,
            "ai_processing_opt_out": bool(self.ai_processing_opt_out),
            "study_timer_enabled": self.study_timer_enabled,
            "max_study_session_minutes": self.max_study_session_minutes,
            "email_verified": self.email_verified,
            "email_verified_at": self.email_verified_at.isoformat() if self.email_verified_at else None,
            "email_preferences": {
                "study_reminders": self.email_study_reminders,
                "quiz_reminders": self.email_quiz_reminders,
                "promotional": self.email_promotional,
                "product_announcements": self.email_product_announcements,
                "progress_summaries": self.email_progress_summaries,
            },
            "profile_picture": self._profile_picture_url(),
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "last_login": self.last_login.isoformat() if self.last_login else None,
            "last_seen": self.last_seen.isoformat() if self.last_seen else None,
            "last_activity_path": self.last_activity_path,
        }
        return data

    def _profile_picture_url(self):
        if not self.profile_picture:
            return None
        # A Cloudinary/S3-backed avatar is stored as a full URL already;
        # a local-disk avatar is stored as just a filename, served via the
        # /api/avatars/<filename> route (see app/routes/avatars.py).
        if self.profile_picture.startswith(("http://", "https://")):
            return self.profile_picture
        return f"/avatars/{self.profile_picture}"


class Semester(db.Model):
    __tablename__ = "semesters"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    semester_name = db.Column(db.String(100), nullable=False)
    program_id = db.Column(db.Integer, db.ForeignKey("programs.id", ondelete="SET NULL"), nullable=True, index=True)
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date, nullable=False)
    status = db.Column(db.String(20), nullable=False, default="Active")  # Active / Closed
    created_at = db.Column(db.DateTime, default=utcnow)

    units = db.relationship("Unit", backref="semester", cascade="all, delete-orphan")

    def to_dict(self):
        return {
            "id": self.id,
            "program_id": self.program_id,
            "semester_name": self.semester_name,
            "start_date": self.start_date.isoformat(),
            "end_date": self.end_date.isoformat(),
            "status": self.status,
        }


class Unit(db.Model):
    __tablename__ = "units"

    id = db.Column(db.Integer, primary_key=True)
    semester_id = db.Column(db.Integer, db.ForeignKey("semesters.id"), nullable=False)
    unit_name = db.Column(db.String(150), nullable=False)
    exam_date = db.Column(db.Date, nullable=False)
    difficulty_level = db.Column(db.String(10), nullable=False, default="Medium")  # Low/Medium/High
    created_at = db.Column(db.DateTime, default=utcnow)

    topics = db.relationship("Topic", backref="unit", cascade="all, delete-orphan")

    def progress(self):
        if not self.topics:
            return 0.0
        scores = [float(t.mastery_score or 0) for t in self.topics]
        return round(sum(scores) / len(scores), 2) if scores else 0.0

    def as_dict(self):
        return {
            "id": self.id,
            "unit_name": self.unit_name,
            "exam_date": self.exam_date.isoformat(),
            "difficulty_level": self.difficulty_level,
            "progress": self.progress(),
            "topic_count": len(self.topics),
        }


class Topic(db.Model):
    __tablename__ = "topics"

    id = db.Column(db.Integer, primary_key=True)
    unit_id = db.Column(db.Integer, db.ForeignKey("units.id"), nullable=False)
    topic_name = db.Column(db.String(150), nullable=False)
    mastery_score = db.Column(db.Numeric(5, 2), default=0.00)
    last_studied = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow)

    __table_args__ = (db.UniqueConstraint("unit_id", "topic_name", name="uq_topic_name_per_unit"),)

    pdf_uploads = db.relationship("DocumentUpload", backref="topic", cascade="all, delete-orphan")
    questions = db.relationship("Question", backref="topic", cascade="all, delete-orphan")
    schedule_entries = db.relationship("ScheduleEntry", backref="topic", cascade="all, delete-orphan")
    quiz_sessions = db.relationship("QuizSession", backref="topic", cascade="all, delete-orphan")

    def as_dict(self):
        return {
            "id": self.id,
            "topic_name": self.topic_name,
            "mastery_score": float(self.mastery_score or 0),
            "last_studied": self.last_studied.isoformat() if self.last_studied else None,
            "question_count": len(self.questions),
        }


class DocumentUpload(db.Model):
    __tablename__ = "pdf_uploads"

    id = db.Column(db.Integer, primary_key=True)
    topic_id = db.Column(db.Integer, db.ForeignKey("topics.id"), nullable=False)
    file_name = db.Column(db.String(255), nullable=False)
    stored_path = db.Column(db.String(500), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="Processing")  # Processing/Completed/Failed
    upload_date = db.Column(db.DateTime, default=utcnow)

    extracted_content = db.relationship(
        "ExtractedContent", backref="pdf_upload", uselist=False, cascade="all, delete-orphan"
    )

    def as_dict(self):
        return {
            "id": self.id,
            "file_name": self.file_name,
            "status": self.status,
            "upload_date": self.upload_date.isoformat(),
        }


# Backwards-compatible Python alias; the physical table name remains unchanged.
PDFUpload = DocumentUpload


class DocumentProcessingJob(db.Model):
    __tablename__ = "document_processing_jobs"

    id = db.Column(db.Integer, primary_key=True)
    document_id = db.Column(db.Integer, db.ForeignKey("pdf_uploads.id"), nullable=False, unique=True, index=True)
    stage = db.Column(db.String(40), nullable=False, default="UPLOADED", index=True)
    status = db.Column(db.String(20), nullable=False, default="pending", index=True)
    attempt_count = db.Column(db.Integer, nullable=False, default=0)
    checkpoint = db.Column(db.JSON, nullable=True)
    last_error = db.Column(db.Text, nullable=True)
    worker_id = db.Column(db.String(120), nullable=True)
    started_at = db.Column(db.DateTime, nullable=True)
    heartbeat_at = db.Column(db.DateTime, nullable=True)
    completed_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class DocumentBackupArtifact(db.Model):
    __tablename__ = "document_backup_artifacts"

    id = db.Column(db.Integer, primary_key=True)
    document_id = db.Column(db.Integer, db.ForeignKey("pdf_uploads.id"), nullable=False, index=True)
    artifact_type = db.Column(db.String(40), nullable=False)
    version = db.Column(db.Integer, nullable=False, default=1)
    storage_reference = db.Column(db.String(700), nullable=False)
    sha256 = db.Column(db.String(64), nullable=False, index=True)
    size_bytes = db.Column(db.BigInteger, nullable=False, default=0)
    status = db.Column(db.String(20), nullable=False, default="verified")
    # Named artifact_metadata, not metadata - `metadata` is a reserved
    # attribute on SQLAlchemy's declarative Model base (it holds the
    # schema's MetaData registry), so a column literally named `metadata`
    # fails at class-definition time on any real SQLAlchemy 2.x release
    # with "Attribute name 'metadata' is reserved when using the
    # Declarative API."
    artifact_metadata = db.Column(db.JSON, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    verified_at = db.Column(db.DateTime, nullable=True)

    __table_args__ = (db.UniqueConstraint("document_id", "artifact_type", "version", name="uq_document_backup_version"),)


class ExtractedContent(db.Model):
    __tablename__ = "extracted_content"

    id = db.Column(db.Integer, primary_key=True)
    pdf_id = db.Column(db.Integer, db.ForeignKey("pdf_uploads.id"), nullable=False, unique=True)
    raw_text = db.Column(db.Text, nullable=False)
    processed_at = db.Column(db.DateTime, default=utcnow)


class Question(db.Model):
    __tablename__ = "questions"

    id = db.Column(db.Integer, primary_key=True)
    topic_id = db.Column(db.Integer, db.ForeignKey("topics.id"), nullable=False)
    question_text = db.Column(db.Text, nullable=False)
    question_type = db.Column(db.String(30), nullable=False)  # definition/explanation/recall/fact/scenario/list/comparison/multiple_choice
    correct_answer = db.Column(db.Text, nullable=False)
    rubric = db.Column(db.JSON, nullable=True)  # weighted criteria for descriptive answers (see rubric_grader)
    alternative_answers = db.Column(db.JSON, nullable=True)  # other accepted wordings; the grader keeps the best match
    options = db.Column(db.JSON, nullable=True)  # four choices for multiple_choice; null for free-text types
    difficulty_level = db.Column(db.String(10), nullable=False, default="Medium")
    # Quality score (0-1) computed by the fuzzy question-quality inference
    # system - see app/services/question_engine.py
    quality_score = db.Column(db.Numeric(4, 3), default=0.0)
    source_hash = db.Column(db.String(64), nullable=True)  # dedup fingerprint
    source_excerpt = db.Column(db.Text, nullable=True)  # bounded source evidence used for generation/judging
    validation_score = db.Column(db.Numeric(4, 3), default=0.0)
    validation_status = db.Column(db.String(20), nullable=False, default="validated")
    bloom_level = db.Column(db.String(20), nullable=True)
    validation_issues = db.Column(db.JSON, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow)

    def as_dict(self):
        return {
            "id": self.id,
            "question_text": self.question_text,
            "question_type": self.question_type,
            "correct_answer": self.correct_answer,
            "options": self.options,
            "difficulty_level": self.difficulty_level,
            "quality_score": float(self.quality_score or 0),
            "validation_score": float(self.validation_score or 0),
            "validation_status": self.validation_status,
            "bloom_level": self.bloom_level,
        }


class QuizSession(db.Model):
    __tablename__ = "quiz_sessions"

    id = db.Column(db.Integer, primary_key=True)
    topic_id = db.Column(db.Integer, db.ForeignKey("topics.id"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    session_date = db.Column(db.DateTime, default=utcnow)
    score = db.Column(db.Numeric(5, 2), nullable=True)
    confidence_rating = db.Column(db.Integer, nullable=True)  # 1-5 self-rated confidence (see report)
    quiz_started_at = db.Column(db.DateTime, nullable=True)
    time_taken_seconds = db.Column(db.Integer, nullable=True)
    # Exact immutable question set presented by this quiz attempt. Students
    # cannot substitute arbitrary questions from the topic during submission.
    question_ids = db.Column(db.JSON, nullable=False, default=list)

    responses = db.relationship("Response", backref="quiz_session", cascade="all, delete-orphan")

    def as_dict(self):
        return {
            "id": self.id,
            "topic_id": self.topic_id,
            "session_date": self.session_date.isoformat(),
            "score": float(self.score) if self.score is not None else None,
            "confidence_rating": self.confidence_rating,
            "quiz_started_at": self.quiz_started_at.isoformat() if self.quiz_started_at else None,
            "time_taken_seconds": self.time_taken_seconds,
            "question_count": len(self.question_ids or []),
        }


class Response(db.Model):
    __tablename__ = "responses"

    id = db.Column(db.Integer, primary_key=True)
    quiz_session_id = db.Column(db.Integer, db.ForeignKey("quiz_sessions.id"), nullable=False)
    question_id = db.Column(db.Integer, db.ForeignKey("questions.id"), nullable=False)
    student_answer = db.Column(db.Text)
    is_correct = db.Column(db.Boolean, nullable=False)
    # Fuzzy match confidence (0-1) from the grading engine - lets a student
    # see *how* correct/incorrect their free-text answer was judged to be.
    match_confidence = db.Column(db.Numeric(4, 3), default=0.0)

    question = db.relationship("Question")

    def as_dict(self):
        return {
            "id": self.id,
            "question_id": self.question_id,
            "question_text": self.question.question_text if self.question else None,
            "correct_answer": self.question.correct_answer if self.question else None,
            "student_answer": self.student_answer,
            "is_correct": self.is_correct,
            "match_confidence": float(self.match_confidence or 0),
        }


class NoteSection(db.Model):
    __tablename__ = "note_sections"

    id = db.Column(db.Integer, primary_key=True)
    pdf_upload_id = db.Column(db.Integer, db.ForeignKey("pdf_uploads.id"), nullable=False)
    title = db.Column(db.String(255), nullable=False)
    start_offset = db.Column(db.Integer, nullable=False, default=0)
    end_offset = db.Column(db.Integer, nullable=False, default=0)
    order_index = db.Column(db.Integer, nullable=False, default=0)
    page_number = db.Column(db.Integer, nullable=True)

    pdf_upload = db.relationship("DocumentUpload", backref=db.backref("sections", cascade="all, delete-orphan"))

    def as_dict(self):
        return {
            "id": self.id, "pdf_upload_id": self.pdf_upload_id, "title": self.title,
            "start_offset": self.start_offset, "end_offset": self.end_offset, "order_index": self.order_index, "page_number": self.page_number,
        }


class AvailabilityWindow(db.Model):
    __tablename__ = "availability_windows"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    day_of_week = db.Column(db.Integer, nullable=False)
    start_time = db.Column(db.Time, nullable=False)
    end_time = db.Column(db.Time, nullable=False)
    break_start_time = db.Column(db.Time, nullable=True)
    break_end_time = db.Column(db.Time, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow)

    def as_dict(self):
        return {
            "id": self.id, "day_of_week": self.day_of_week,
            "start_time": self.start_time.strftime("%H:%M"), "end_time": self.end_time.strftime("%H:%M"),
            "break_start_time": self.break_start_time.strftime("%H:%M") if self.break_start_time else None,
            "break_end_time": self.break_end_time.strftime("%H:%M") if self.break_end_time else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class UnavailablePeriod(db.Model):
    __tablename__ = "unavailable_periods"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    start_datetime = db.Column(db.DateTime, nullable=False)
    end_datetime = db.Column(db.DateTime, nullable=False)
    reason = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow)

    def as_dict(self):
        return {
            "id": self.id, "start_datetime": self.start_datetime.isoformat(),
            "end_datetime": self.end_datetime.isoformat(), "reason": self.reason,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class IssueReport(db.Model):
    __tablename__ = "issue_reports"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    description = db.Column(db.Text, nullable=False)
    affected_feature = db.Column(db.String(100), nullable=True)
    screenshot_reference = db.Column(db.String(500), nullable=True)
    status = db.Column(db.String(20), nullable=False, default="open")
    admin_notes = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow)

    user = db.relationship("User", backref=db.backref("issue_reports", cascade="all, delete-orphan"))

    def as_dict(self):
        return {
            "id": self.id, "user_id": self.user_id, "user_name": self.user.name if self.user else None,
            "user_email": self.user.email if self.user else None, "description": self.description,
            "affected_feature": self.affected_feature, "screenshot_reference": self.screenshot_reference,
            "status": self.status, "admin_notes": self.admin_notes,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class ScheduleEntry(db.Model):
    __tablename__ = "schedule_entries"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    topic_id = db.Column(db.Integer, db.ForeignKey("topics.id"), nullable=False)
    scheduled_date = db.Column(db.Date, nullable=False)
    duration_minutes = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(20), nullable=False, default="Pending")  # Pending/InProgress/Completed
    scheduled_start_time = db.Column(db.Time, nullable=True)
    started_at = db.Column(db.DateTime, nullable=True)
    ended_at = db.Column(db.DateTime, nullable=True)
    is_paused = db.Column(db.Boolean, nullable=False, default=False)
    paused_at = db.Column(db.DateTime, nullable=True)
    total_paused_seconds = db.Column(db.Integer, nullable=False, default=0)
    actual_duration_seconds = db.Column(db.Integer, nullable=True)
    extended_minutes = db.Column(db.Integer, nullable=False, default=0)
    missed_notified = db.Column(db.Boolean, nullable=False, default=False)
    reminder_notified = db.Column(db.Boolean, nullable=False, default=False)
    allocated_section_id = db.Column(db.Integer, db.ForeignKey("note_sections.id"), nullable=True)
    # `as_dict()` below and routes/schedule.py both read `self.allocated_section`
    # as a relationship object (`.title`, section metadata), but only the raw
    # `allocated_section_id` FK column was ever declared - so any schedule
    # entry with (or without) a section allocated raised AttributeError:
    # 'ScheduleEntry' object has no attribute 'allocated_section' the moment
    # it was serialised, which is every GET /api/schedule call.
    allocated_section = db.relationship("NoteSection")
    allocated_start_offset = db.Column(db.Integer, nullable=True)
    allocated_end_offset = db.Column(db.Integer, nullable=True)
    study_objective = db.Column(db.Text, nullable=True)
    study_action = db.Column(db.Text, nullable=True)
    success_check = db.Column(db.Text, nullable=True)
    allocation_reason = db.Column(db.Text, nullable=True)
    ai_planned = db.Column(db.Boolean, nullable=False, default=False)
    # Written by routes/schedule.py when a timetable is generated; these
    # columns were missing from the model, so generation raised
    # "'activity_type' is an invalid keyword argument for ScheduleEntry".
    activity_type = db.Column(db.String(30), nullable=True)
    ai_confidence = db.Column(db.Float, nullable=True)
    environment_plan = db.Column(db.JSON, nullable=True)
    scheduling_rationale = db.Column(db.JSON, nullable=True)   # GPDW arithmetic + sentence: why this topic got this time
    generation_batch = db.Column(db.Integer, nullable=False, default=1)  # tracks adaptation history
    created_at = db.Column(db.DateTime, default=utcnow)

    def as_dict(self):
        return {
            "id": self.id,
            "topic_id": self.topic_id,
            "topic_name": self.topic.topic_name if self.topic else None,
            "unit_name": self.topic.unit.unit_name if self.topic and self.topic.unit else None,
            "scheduled_date": self.scheduled_date.isoformat(),
            "scheduled_start_time": self.scheduled_start_time.strftime("%H:%M") if self.scheduled_start_time else None,
            "scheduled_end_time": (datetime.combine(self.scheduled_date, self.scheduled_start_time) + timedelta(minutes=self.duration_minutes)).strftime("%H:%M") if self.scheduled_start_time else None,
            "duration_minutes": self.duration_minutes,
            "status": self.status,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "ended_at": self.ended_at.isoformat() if self.ended_at else None,
            "is_paused": self.is_paused,
            "total_paused_seconds": self.total_paused_seconds or 0,
            "actual_duration_seconds": self.actual_duration_seconds,
            "extended_minutes": self.extended_minutes or 0,
            "allocated_section_id": self.allocated_section_id,
            "allocated_section_title": self.allocated_section.title if self.allocated_section else None,
            "allocated_start_offset": self.allocated_start_offset,
            "allocated_end_offset": self.allocated_end_offset,
            "study_objective": self.study_objective,
            "study_action": self.study_action,
            "success_check": self.success_check,
            "allocation_reason": self.allocation_reason,
            "ai_planned": bool(self.ai_planned),
            "generation_batch": self.generation_batch,
            "activity_type": self.activity_type,
            "ai_confidence": self.ai_confidence,
            "environment_plan": self.environment_plan,
            "why_this_time": (self.scheduling_rationale or {}).get("text"),
            "scheduling_rationale": self.scheduling_rationale,
        }


class EmailVerificationChallenge(db.Model):
    """Short-lived, single-use email verification challenge.

    Only the SHA-256 digest of the OTP is stored; the plaintext OTP exists
    only long enough to render the transactional email.
    """
    __tablename__ = "email_verification_challenges"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    otp_hash = db.Column(db.String(64), nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False, index=True)
    attempts = db.Column(db.Integer, nullable=False, default=0)
    consumed_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    user = db.relationship("User", backref=db.backref("email_verification_challenges", cascade="all, delete-orphan"))


class EmailOutbox(db.Model):
    """Durable transactional-email outbox with idempotency and retry state."""
    __tablename__ = "email_outbox"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True, index=True)
    recipient = db.Column(db.String(320), nullable=False)
    event_type = db.Column(db.String(60), nullable=False, index=True)
    event_key = db.Column(db.String(255), nullable=False, unique=True, index=True)
    category = db.Column(db.String(40), nullable=False, default="transactional")
    critical = db.Column(db.Boolean, nullable=False, default=False)
    subject = db.Column(db.String(255), nullable=False)
    html_body = db.Column(db.Text, nullable=False)
    text_body = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(20), nullable=False, default="pending", index=True)
    attempts = db.Column(db.Integer, nullable=False, default=0)
    next_attempt_at = db.Column(db.DateTime, nullable=True, index=True)
    sent_at = db.Column(db.DateTime, nullable=True)
    last_error = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    user = db.relationship("User", backref=db.backref("email_outbox", lazy="dynamic"))


class Notification(db.Model):
    __tablename__ = "notifications"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    message = db.Column(db.Text, nullable=False)
    type = db.Column(db.String(30), nullable=False)  # reminder/quiz_unlock/mastery_drop/system
    is_read = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, default=utcnow)

    def as_dict(self):
        return {
            "id": self.id,
            "message": self.message,
            "type": self.type,
            "is_read": self.is_read,
            "created_at": self.created_at.isoformat(),
        }


class ReportLog(db.Model):
    __tablename__ = "report_logs"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    report_type = db.Column(db.String(30), nullable=False)
    file_path = db.Column(db.Text, nullable=False)
    generated_at = db.Column(db.DateTime, default=utcnow)

    def as_dict(self):
        return {
            "id": self.id,
            "report_type": self.report_type,
            "generated_at": self.generated_at.isoformat(),
        }


class IPBan(db.Model):
    """Manually block a specific IP address, checked on every request
    alongside (and independently of) the country/VPN geo-restriction -
    lets the Super Administrator immediately cut off a specific abusive
    address without waiting on or depending on the geo-IP provider."""

    __tablename__ = "ip_bans"

    id = db.Column(db.Integer, primary_key=True)
    ip_address = db.Column(db.String(64), nullable=False, unique=True)
    reason = db.Column(db.String(255), nullable=True)
    banned_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow)

    def as_dict(self):
        return {
            "id": self.id,
            "ip_address": self.ip_address,
            "reason": self.reason,
            "created_at": self.created_at.isoformat(),
        }


class SubscriptionPlan(db.Model):
    """A purchasable plan (e.g. 'Premium Monthly'). Kept as a table rather
    than hard-coded constants so the Super Administrator can add/adjust
    plans and prices without a code deploy."""

    __tablename__ = "subscription_plans"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    price_kes = db.Column(db.Numeric(10, 2), nullable=False)
    duration_days = db.Column(db.Integer, nullable=False, default=30)
    description = db.Column(db.String(255), nullable=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)

    def as_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "price_kes": float(self.price_kes),
            "duration_days": self.duration_days,
            "description": self.description,
            "is_active": self.is_active,
        }


class Subscription(db.Model):
    """A student's current/past subscription to a plan. status tracks the
    lifecycle: pending (STK push sent, awaiting M-Pesa callback), active,
    expired, cancelled."""

    __tablename__ = "subscriptions"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    plan_id = db.Column(db.Integer, db.ForeignKey("subscription_plans.id"), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="pending")  # pending/active/expired/cancelled
    starts_at = db.Column(db.DateTime, nullable=True)
    expires_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow)

    plan = db.relationship("SubscriptionPlan")

    def as_dict(self):
        return {
            "id": self.id,
            "plan": self.plan.as_dict() if self.plan else None,
            "status": self.status,
            "starts_at": self.starts_at.isoformat() if self.starts_at else None,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
        }


class Discount(db.Model):
    __tablename__ = "discounts"

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(50), nullable=True, unique=True)
    percent_off = db.Column(db.Integer, nullable=False)
    duration_days = db.Column(db.Integer, nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, default=utcnow)

    def as_dict(self):
        return {
            "id": self.id, "code": self.code, "percent_off": self.percent_off,
            "duration_days": self.duration_days, "created_by": self.created_by,
            "is_active": self.is_active, "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class UserDiscount(db.Model):
    __tablename__ = "user_discounts"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    discount_id = db.Column(db.Integer, db.ForeignKey("discounts.id"), nullable=False)
    granted_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    expires_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow)

    discount = db.relationship("Discount")

    def as_dict(self):
        return {
            "id": self.id, "user_id": self.user_id, "discount_id": self.discount_id,
            "discount": self.discount.as_dict() if self.discount else None,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class Payment(db.Model):
    """One row per M-Pesa (Daraja) transaction attempt, providing a full
    audit trail independent of the Subscription it activates - kept even
    if a payment fails or is never completed, for reconciliation."""

    __tablename__ = "payments"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    subscription_id = db.Column(db.Integer, db.ForeignKey("subscriptions.id"), nullable=True)
    amount_kes = db.Column(db.Numeric(10, 2), nullable=False)
    phone_number = db.Column(db.String(20), nullable=False)
    merchant_request_id = db.Column(db.String(100), nullable=True)
    checkout_request_id = db.Column(db.String(100), nullable=True, index=True)
    mpesa_receipt = db.Column(db.String(50), nullable=True)
    status = db.Column(db.String(20), nullable=False, default="pending")  # pending/success/failed/cancelled
    result_description = db.Column(db.String(255), nullable=True)
    raw_callback = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)

    def as_dict(self):
        return {
            "id": self.id,
            "amount_kes": float(self.amount_kes),
            "phone_number": self.phone_number,
            "mpesa_receipt": self.mpesa_receipt,
            "status": self.status,
            "result_description": self.result_description,
            "created_at": self.created_at.isoformat(),
        }


class SystemSetting(db.Model):
    """Key/value store for admin-configurable global settings, e.g. the
    default mastery threshold (FR-ADMIN-05)."""

    __tablename__ = "system_settings"

    key = db.Column(db.String(100), primary_key=True)
    value = db.Column(db.String(255), nullable=False)


class Announcement(db.Model):
    """System-wide broadcast messages created by an Administrator or the
    Super Administrator - e.g. 'Scheduled maintenance tonight 11pm-1am' or
    'Experiencing intermittent downtime, investigating'. Shown as a banner
    to every logged-in user (any role) regardless of their personal
    notification preferences, since these are operational/system messages
    rather than personal study reminders."""

    __tablename__ = "announcements"

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(150), nullable=False)
    message = db.Column(db.Text, nullable=False)
    severity = db.Column(db.String(20), nullable=False, default="info")  # info/warning/critical
    created_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    starts_at = db.Column(db.DateTime, default=utcnow)
    ends_at = db.Column(db.DateTime, nullable=True)  # null = no scheduled end, manually dismissed by an admin
    created_at = db.Column(db.DateTime, default=utcnow)

    def as_dict(self):
        return {
            "id": self.id,
            "title": self.title,
            "message": self.message,
            "severity": self.severity,
            "is_active": self.is_active,
            "starts_at": self.starts_at.isoformat() if self.starts_at else None,
            "ends_at": self.ends_at.isoformat() if self.ends_at else None,
            "created_at": self.created_at.isoformat(),
        }


class AuditLog(db.Model):
    """Immutable log of every administrative / super-administrative action,
    supporting institutional accountability (SDS Section 15) and giving the
    Super Administrator full oversight of the system."""

    __tablename__ = "audit_logs"

    id = db.Column(db.Integer, primary_key=True)
    actor_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    actor_email = db.Column(db.String(150), nullable=True)
    action = db.Column(db.String(100), nullable=False)
    target_type = db.Column(db.String(50), nullable=True)
    target_id = db.Column(db.Integer, nullable=True)
    details = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow)

    def as_dict(self):
        return {
            "id": self.id,
            "actor_email": self.actor_email,
            "action": self.action,
            "target_type": self.target_type,
            "target_id": self.target_id,
            "details": self.details,
            "created_at": self.created_at.isoformat(),
        }



class UserSession(db.Model):
    """One signed-in device/browser. The row id is the token's `jti`, so a single
    session can be revoked without signing the user out everywhere."""
    __tablename__ = "user_sessions"
    id = db.Column(db.String(64), primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    last_seen = db.Column(db.DateTime, default=utcnow, nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False, index=True)
    revoked_at = db.Column(db.DateTime, nullable=True)
    user_agent = db.Column(db.String(255), nullable=True)
    ip = db.Column(db.String(45), nullable=True)

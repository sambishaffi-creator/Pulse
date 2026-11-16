"""Models for StudyPulse's adaptive-intelligence feature set: spaced
repetition, risk scoring, the knowledge graph, focus tracking, academic
goals, exam simulations, study groups, portfolios, AI-output review, source
grounding fragments, and security-event logging.

RECOVERY NOTE: this file previously contained a stray, unused duplicate of
app/services/ai_service.py instead of the model classes below, which meant
every one of app/routes/intelligence.py, app/routes/schedule.py,
app/routes/quiz.py, and app/tasks.py failed to import (they all import
model classes such as ReviewItem, SourceFragment, AIReviewItem, and
KnowledgeNode from this module), so the backend could not start at all. The
duplicate content was not referenced from anywhere else - schedule.py
already imports session_environment/session_objective from
app.services.ai_service, the real, current copy of that logic - so it was
safe to remove entirely. The classes below were reconstructed from every
call site across app/routes/, app/tasks.py, and tests/ that constructs,
queries, or reads attributes on each class, matching the columns, defaults,
and relationships those call sites already assume.
"""
from app.extensions import db
from app.utils.time_utils import utcnow

# Every foreign key below declares an explicit ON DELETE rule. Without one,
# PostgreSQL rejects deleting a user / unit / topic / document that still has
# rows here (e.g. superadmin "remove user", or deleting a unit) with an
# IntegrityError. Personal data cascades away with its owner; audit-style
# references (AI review history) are set to NULL instead so history survives.


class ReviewItem(db.Model):
    """Spaced-repetition state for one (user, topic) pair. Scored via a
    lightweight SM-2-style algorithm in routes/quiz.py and
    routes/intelligence.py: interval_days grows with successful reviews,
    ease adjusts up or down, and due_at is pushed out accordingly."""
    __tablename__ = "review_items"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    topic_id = db.Column(db.Integer, db.ForeignKey("topics.id", ondelete="CASCADE"), nullable=False, index=True)
    due_at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)
    interval_days = db.Column(db.Integer, default=1, nullable=False)
    repetitions = db.Column(db.Integer, default=0, nullable=False)
    ease = db.Column(db.Float, default=2.5, nullable=False)
    last_score = db.Column(db.Float, nullable=True)

    topic = db.relationship("Topic")

    __table_args__ = (db.UniqueConstraint("user_id", "topic_id", name="uq_review_item_user_topic"),)

    def __init__(self, **kwargs):
        # Column(default=...) only fires at INSERT time, so a freshly
        # constructed (not yet flushed) item would otherwise hold None for
        # these fields and `interval_days * ease` in the scheduling code
        # would raise a TypeError on a topic's very first review.
        kwargs.setdefault("interval_days", 1)
        kwargs.setdefault("repetitions", 0)
        kwargs.setdefault("ease", 2.5)
        kwargs.setdefault("due_at", utcnow())
        super().__init__(**kwargs)


class SourceFragment(db.Model):
    """A paragraph-sized, offset-addressable chunk of an uploaded
    document's extracted text, used both to ground AI tutor answers in the
    student's own authorized source material (routes/intelligence.py) and
    to allocate exact source excerpts to scheduled study sessions
    (routes/schedule.py). Rebuilt by app/tasks.py whenever a document's
    structure is (re)processed."""
    __tablename__ = "source_fragments"

    id = db.Column(db.Integer, primary_key=True)
    document_id = db.Column(db.Integer, db.ForeignKey("pdf_uploads.id", ondelete="CASCADE"), nullable=False, index=True)
    section_id = db.Column(db.Integer, db.ForeignKey("note_sections.id", ondelete="SET NULL"), nullable=True, index=True)
    embedding = db.Column(db.JSON, nullable=True)            # vector from the configured embeddings model
    embedding_model = db.Column(db.String(80), nullable=True)  # which model produced it (a change re-embeds)
    ordinal = db.Column(db.Integer, nullable=False, default=0)
    start_offset = db.Column(db.Integer, nullable=False, default=0)
    end_offset = db.Column(db.Integer, nullable=False, default=0)
    page_number = db.Column(db.Integer, nullable=True)
    paragraph_index = db.Column(db.Integer, nullable=False, default=0)
    text_hash = db.Column(db.String(64), nullable=False, index=True)
    text = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)


class AIReviewItem(db.Model):
    """A human-review queue entry raised whenever an AI-generated output
    (a scheduled session's environment plan, a generated question, ...)
    comes back with low grounding/validation confidence. target_type +
    target_id is a lightweight polymorphic reference (e.g. "schedule_entry"
    / entry id, or "question" / question id) rather than a foreign key,
    since it can point at more than one table."""
    __tablename__ = "ai_review_items"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    review_type = db.Column(db.String(60), nullable=False)
    target_type = db.Column(db.String(60), nullable=False)
    target_id = db.Column(db.Integer, nullable=True)
    severity = db.Column(db.String(20), nullable=False, default="medium")
    reason = db.Column(db.Text, nullable=True)
    payload = db.Column(db.JSON, nullable=True)
    status = db.Column(db.String(20), nullable=False, default="open", index=True)
    reviewer_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewer_note = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)
    reviewed_at = db.Column(db.DateTime, nullable=True)


class KnowledgeNode(db.Model):
    """One node in a student's personal knowledge graph, normally kept in
    sync 1:1 with a Topic (see routes/intelligence.py's knowledge_graph()
    and routes/schedule.py's session generation), but tracked separately so
    it can carry its own learning objective and prerequisite links without
    changing the Topic schema."""
    __tablename__ = "knowledge_nodes"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    topic_id = db.Column(db.Integer, db.ForeignKey("topics.id", ondelete="CASCADE"), nullable=False, index=True)
    name = db.Column(db.String(150), nullable=False)
    mastery = db.Column(db.Float, default=0.0, nullable=False)
    learning_objective = db.Column(db.Text, nullable=True)
    prerequisite_ids = db.Column(db.JSON, nullable=True)

    __table_args__ = (db.UniqueConstraint("user_id", "topic_id", name="uq_knowledge_node_user_topic"),)


class KnowledgeEdge(db.Model):
    """A directed relationship (e.g. "prerequisite") between two of a
    user's KnowledgeNode entries."""
    __tablename__ = "knowledge_edges"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    source_id = db.Column(db.Integer, db.ForeignKey("knowledge_nodes.id", ondelete="CASCADE"), nullable=False, index=True)
    target_id = db.Column(db.Integer, db.ForeignKey("knowledge_nodes.id", ondelete="CASCADE"), nullable=False, index=True)
    relation = db.Column(db.String(40), nullable=False, default="prerequisite")

    __table_args__ = (db.UniqueConstraint("user_id", "source_id", "target_id", name="uq_knowledge_edge_pair"),)


class RiskSnapshot(db.Model):
    """A point-in-time record of a unit's computed exam-readiness risk
    score (see _risk() in routes/intelligence.py), refreshed at most once
    an hour per unit so the /overview endpoint has recent history to trend
    against without recomputing every visit."""
    __tablename__ = "risk_snapshots"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    unit_id = db.Column(db.Integer, db.ForeignKey("units.id", ondelete="CASCADE"), nullable=False, index=True)
    score = db.Column(db.Float, nullable=False)
    level = db.Column(db.String(20), nullable=False)
    reasons = db.Column(db.JSON, nullable=True)
    calculated_at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)


class FocusSession(db.Model):
    """One Pomodoro-style timed focus session logged by the student."""
    __tablename__ = "focus_sessions"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    started_at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)
    ended_at = db.Column(db.DateTime, nullable=True)
    planned_minutes = db.Column(db.Integer, nullable=False, default=25)
    focused_seconds = db.Column(db.Integer, nullable=False, default=0)
    interruptions = db.Column(db.Integer, nullable=False, default=0)


class AcademicGoal(db.Model):
    """A student-set target, e.g. reach a given mastery level in a unit by
    a due date."""
    __tablename__ = "academic_goals"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    unit_id = db.Column(db.Integer, db.ForeignKey("units.id", ondelete="CASCADE"), nullable=True, index=True)
    title = db.Column(db.String(160), nullable=False)
    target_type = db.Column(db.String(40), nullable=False, default="mastery")
    target_value = db.Column(db.Float, nullable=False, default=70.0)
    due_date = db.Column(db.Date, nullable=True)
    status = db.Column(db.String(20), nullable=False, default="active", index=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)


class StudyGroup(db.Model):
    """A student-created study group, joined by other students via
    invite_code."""
    __tablename__ = "study_groups"

    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text, nullable=True)
    invite_code = db.Column(db.String(32), nullable=False, unique=True, index=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)


class StudyGroupMember(db.Model):
    """Membership of a user in a StudyGroup."""
    __tablename__ = "study_group_members"

    id = db.Column(db.Integer, primary_key=True)
    group_id = db.Column(db.Integer, db.ForeignKey("study_groups.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    role = db.Column(db.String(20), nullable=False, default="member")
    joined_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    __table_args__ = (db.UniqueConstraint("group_id", "user_id", name="uq_study_group_member"),)


class PortfolioItem(db.Model):
    """A student-curated portfolio entry (achievement, project, artifact,
    ...) with optional supporting evidence and a free-form skills list."""
    __tablename__ = "portfolio_items"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title = db.Column(db.String(180), nullable=False)
    item_type = db.Column(db.String(50), nullable=False, default="achievement")
    description = db.Column(db.Text, nullable=True)
    evidence_url = db.Column(db.String(500), nullable=True)
    skills = db.Column(db.JSON, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)


class ExamSimulation(db.Model):
    """A timed mock exam built from a fixed set of question-bank items,
    scored by averaging the quiz sessions the student links to it via
    /exam-simulations/<id>/complete."""
    __tablename__ = "exam_simulations"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    unit_id = db.Column(db.Integer, db.ForeignKey("units.id", ondelete="CASCADE"), nullable=True, index=True)
    question_ids = db.Column(db.JSON, nullable=False)
    duration_minutes = db.Column(db.Integer, nullable=False, default=60)
    score = db.Column(db.Float, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    completed_at = db.Column(db.DateTime, nullable=True)


class SecurityEvent(db.Model):
    """A per-user security-relevant event (login, password change, force
    logout, ...) for display on the /intelligence/security dashboard.

    Note: as of this recovery, nothing in the codebase writes to this
    table yet - auth.py, superadmin.py, etc. use app/services/audit.py's
    AuditLog for admin-facing audit trails, but nothing calls
    db.session.add(SecurityEvent(...)) for the user-facing security
    center. The route that reads it (GET /api/intelligence/security)
    will therefore correctly run, but always report an empty events list,
    until something is wired up to populate it - most naturally, a call
    from auth.py's login/logout/password-change handlers."""
    __tablename__ = "security_events"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    event_type = db.Column(db.String(60), nullable=False)
    ip_address = db.Column(db.String(64), nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)


class AssignmentAnalysis(db.Model):
    """A saved requirements breakdown of a pasted assignment brief, either
    AI-extracted or, when AI is unavailable, produced by the deterministic
    bullet/heading heuristic in routes/intelligence.py."""
    __tablename__ = "assignment_analyses"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title = db.Column(db.String(180), nullable=False)
    source_text = db.Column(db.Text, nullable=False)
    requirements = db.Column(db.JSON, nullable=True)
    coverage = db.Column(db.Float, nullable=False, default=0.0)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)


class EvidenceEvent(db.Model):
    """Immutable learner evidence used by the V13 decision engine.

    Evidence is deliberately separate from the current learner state.  The
    decision engine can therefore recompute a recommendation from observed
    events instead of trusting a single mutable mastery field.
    """
    __tablename__ = "evidence_events"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    topic_id = db.Column(db.Integer, db.ForeignKey("topics.id", ondelete="CASCADE"), nullable=True, index=True)
    unit_id = db.Column(db.Integer, db.ForeignKey("units.id", ondelete="CASCADE"), nullable=True, index=True)
    event_type = db.Column(db.String(50), nullable=False, index=True)
    source_type = db.Column(db.String(50), nullable=False, default="system")
    source_id = db.Column(db.Integer, nullable=True)
    value = db.Column(db.Float, nullable=True)
    confidence = db.Column(db.Float, nullable=True)
    payload = db.Column(db.JSON, nullable=True)
    occurred_at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)


class PriorityDecision(db.Model):
    """Versioned, explainable prioritisation output for a learner/topic."""
    __tablename__ = "priority_decisions"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    topic_id = db.Column(db.Integer, db.ForeignKey("topics.id", ondelete="CASCADE"), nullable=False, index=True)
    unit_id = db.Column(db.Integer, db.ForeignKey("units.id", ondelete="CASCADE"), nullable=False, index=True)
    score = db.Column(db.Float, nullable=False)
    level = db.Column(db.String(20), nullable=False, index=True)
    evidence = db.Column(db.JSON, nullable=False, default=dict)
    reasons = db.Column(db.JSON, nullable=False, default=list)
    recommended_action = db.Column(db.String(80), nullable=False)
    expected_benefit = db.Column(db.Text, nullable=True)
    estimated_minutes = db.Column(db.Integer, nullable=True)
    confidence = db.Column(db.Float, nullable=False, default=0.0)
    engine_version = db.Column(db.String(30), nullable=False, default="v13.0")
    calculated_at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)


class Misconception(db.Model):
    """Persistent diagnosis of a recurring misconception pattern."""
    __tablename__ = "misconceptions"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    topic_id = db.Column(db.Integer, db.ForeignKey("topics.id", ondelete="CASCADE"), nullable=False, index=True)
    concept_key = db.Column(db.String(160), nullable=False)
    description = db.Column(db.Text, nullable=False)
    evidence_count = db.Column(db.Integer, nullable=False, default=1)
    severity = db.Column(db.Float, nullable=False, default=0.5)
    last_seen_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    resolved_at = db.Column(db.DateTime, nullable=True)
    metadata_json = db.Column(db.JSON, nullable=True)

    __table_args__ = (db.UniqueConstraint("user_id", "topic_id", "concept_key", name="uq_misconception_user_topic_key"),)

# ---------------------------------------------------------------------------
# StudyPulse V13 canonical academic decision model
# ---------------------------------------------------------------------------

class Program(db.Model):
    __tablename__ = "programs"
    id = db.Column(db.Integer, primary_key=True)
    institution_name = db.Column(db.String(180), nullable=True)
    name = db.Column(db.String(180), nullable=False)
    code = db.Column(db.String(80), nullable=True, index=True)
    level = db.Column(db.String(60), nullable=True)
    metadata_json = db.Column(db.JSON, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)


class AcademicObjective(db.Model):
    __tablename__ = "academic_objectives"
    id = db.Column(db.Integer, primary_key=True)
    unit_id = db.Column(db.Integer, db.ForeignKey("units.id", ondelete="CASCADE"), nullable=False, index=True)
    title = db.Column(db.String(220), nullable=False)
    description = db.Column(db.Text, nullable=True)
    source_type = db.Column(db.String(40), nullable=False, default="student")
    source_id = db.Column(db.Integer, nullable=True)
    confidence = db.Column(db.Float, nullable=False, default=0.5)
    status = db.Column(db.String(30), nullable=False, default="UNVERIFIED")
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)


class Concept(db.Model):
    __tablename__ = "concepts"
    id = db.Column(db.Integer, primary_key=True)
    topic_id = db.Column(db.Integer, db.ForeignKey("topics.id", ondelete="CASCADE"), nullable=False, index=True)
    concept_key = db.Column(db.String(180), nullable=False)
    title = db.Column(db.String(220), nullable=False)
    description = db.Column(db.Text, nullable=True)
    importance = db.Column(db.Float, nullable=False, default=0.5)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    __table_args__ = (db.UniqueConstraint("topic_id", "concept_key", name="uq_concept_topic_key"),)


class ConceptEdge(db.Model):
    __tablename__ = "concept_edges"
    id = db.Column(db.Integer, primary_key=True)
    from_concept_id = db.Column(db.Integer, db.ForeignKey("concepts.id", ondelete="CASCADE"), nullable=False, index=True)
    to_concept_id = db.Column(db.Integer, db.ForeignKey("concepts.id", ondelete="CASCADE"), nullable=False, index=True)
    relation = db.Column(db.String(40), nullable=False, default="related")
    weight = db.Column(db.Float, nullable=False, default=1.0)
    provenance_id = db.Column(db.Integer, nullable=True)
    confidence = db.Column(db.Float, nullable=False, default=0.5)
    evidence = db.Column(db.JSON, nullable=True)   # e.g. {"method": "TCCL", "shared_terms": [...]}
    __table_args__ = (db.UniqueConstraint("from_concept_id", "to_concept_id", "relation", name="uq_concept_edge"),)


class LearnerState(db.Model):
    __tablename__ = "learner_states"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    topic_id = db.Column(db.Integer, db.ForeignKey("topics.id", ondelete="CASCADE"), nullable=False, index=True)
    mastery_estimate = db.Column(db.Float, nullable=False, default=0.0)
    uncertainty = db.Column(db.Float, nullable=False, default=1.0)
    retention_estimate = db.Column(db.Float, nullable=False, default=0.0)
    confidence_bias = db.Column(db.Float, nullable=False, default=0.0)
    recent_accuracy = db.Column(db.Float, nullable=True)
    recent_speed = db.Column(db.Float, nullable=True)
    attempt_count = db.Column(db.Integer, nullable=False, default=0)
    correct_count = db.Column(db.Integer, nullable=False, default=0)
    last_evidence_at = db.Column(db.DateTime, nullable=True)
    model_version = db.Column(db.String(40), nullable=False, default="v13.0")
    mastery_detail = db.Column(db.JSON, nullable=True)   # DWRM+RAM breakdown: raw mastery, interval, stability, trend
    updated_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    __table_args__ = (db.UniqueConstraint("user_id", "topic_id", name="uq_learner_state_user_topic"),)


class SessionEvent(db.Model):
    __tablename__ = "session_events"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    schedule_entry_id = db.Column(db.Integer, db.ForeignKey("schedule_entries.id", ondelete="CASCADE"), nullable=True, index=True)
    event_type = db.Column(db.String(40), nullable=False, index=True)
    occurred_at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)
    elapsed_seconds = db.Column(db.Integer, nullable=True)
    payload = db.Column(db.JSON, nullable=True)


class ActivityRecommendation(db.Model):
    __tablename__ = "activity_recommendations"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    topic_id = db.Column(db.Integer, db.ForeignKey("topics.id", ondelete="CASCADE"), nullable=False, index=True)
    activity_type = db.Column(db.String(50), nullable=False)
    source_id = db.Column(db.Integer, nullable=True)
    objective = db.Column(db.Text, nullable=True)
    success_criteria = db.Column(db.Text, nullable=True)
    rationale = db.Column(db.JSON, nullable=True)
    priority_decision_id = db.Column(db.Integer, db.ForeignKey("priority_decisions.id", ondelete="SET NULL"), nullable=True)
    estimated_minutes = db.Column(db.Integer, nullable=False, default=30)
    status = db.Column(db.String(30), nullable=False, default="recommended")
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)


class ContentArtifact(db.Model):
    __tablename__ = "content_artifacts"
    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    topic_id = db.Column(db.Integer, db.ForeignKey("topics.id", ondelete="CASCADE"), nullable=True, index=True)
    document_upload_id = db.Column(db.Integer, db.ForeignKey("pdf_uploads.id", ondelete="CASCADE"), nullable=True, index=True)
    artifact_type = db.Column(db.String(50), nullable=False)
    title = db.Column(db.String(255), nullable=True)
    status = db.Column(db.String(30), nullable=False, default="UNVERIFIED")
    visibility = db.Column(db.String(30), nullable=False, default="PRIVATE")
    checksum = db.Column(db.String(128), nullable=True, index=True)
    mime_type = db.Column(db.String(120), nullable=True)
    metadata_json = db.Column(db.JSON, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)


class ContentChunk(db.Model):
    __tablename__ = "content_chunks"
    id = db.Column(db.Integer, primary_key=True)
    artifact_id = db.Column(db.Integer, db.ForeignKey("content_artifacts.id", ondelete="CASCADE"), nullable=False, index=True)
    page_number = db.Column(db.Integer, nullable=True)
    section = db.Column(db.String(255), nullable=True)
    paragraph_index = db.Column(db.Integer, nullable=True)
    content = db.Column(db.Text, nullable=False)
    content_hash = db.Column(db.String(128), nullable=True, index=True)
    extraction_method = db.Column(db.String(50), nullable=True)
    extraction_confidence = db.Column(db.Float, nullable=False, default=0.5)
    metadata_json = db.Column(db.JSON, nullable=True)


class ProvenanceRecord(db.Model):
    __tablename__ = "provenance_records"
    id = db.Column(db.Integer, primary_key=True)
    artifact_id = db.Column(db.Integer, db.ForeignKey("content_artifacts.id", ondelete="CASCADE"), nullable=True, index=True)
    source_type = db.Column(db.String(50), nullable=False)
    source_id = db.Column(db.Integer, nullable=True)
    source_locator = db.Column(db.String(500), nullable=True)
    excerpt = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(30), nullable=False, default="UNVERIFIED")
    confidence = db.Column(db.Float, nullable=False, default=0.5)
    metadata_json = db.Column(db.JSON, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)


class ExamBlueprint(db.Model):
    __tablename__ = "exam_blueprints"
    id = db.Column(db.Integer, primary_key=True)
    unit_id = db.Column(db.Integer, db.ForeignKey("units.id", ondelete="CASCADE"), nullable=False, index=True)
    source_count = db.Column(db.Integer, nullable=False, default=0)
    date_from = db.Column(db.Date, nullable=True)
    date_to = db.Column(db.Date, nullable=True)
    observed_evidence = db.Column(db.JSON, nullable=False, default=dict)
    inferred_patterns = db.Column(db.JSON, nullable=False, default=dict)
    confidence = db.Column(db.Float, nullable=False, default=0.0)
    limitations = db.Column(db.JSON, nullable=False, default=list)
    version = db.Column(db.String(30), nullable=False, default="v13.0")
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)


class QuestionProvenance(db.Model):
    __tablename__ = "question_provenance"
    id = db.Column(db.Integer, primary_key=True)
    question_id = db.Column(db.Integer, db.ForeignKey("questions.id", ondelete="CASCADE"), nullable=False, index=True)
    provenance_type = db.Column(db.String(40), nullable=False)
    artifact_id = db.Column(db.Integer, db.ForeignKey("content_artifacts.id", ondelete="SET NULL"), nullable=True, index=True)
    source_locator = db.Column(db.String(500), nullable=True)
    source_excerpt = db.Column(db.Text, nullable=True)
    authenticity = db.Column(db.String(30), nullable=False, default="UNVERIFIED")
    copyright_status = db.Column(db.String(40), nullable=True)
    permissions = db.Column(db.JSON, nullable=True)
    confidence = db.Column(db.Float, nullable=False, default=0.5)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)


class MockExam(db.Model):
    __tablename__ = "mock_exams"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    unit_id = db.Column(db.Integer, db.ForeignKey("units.id", ondelete="CASCADE"), nullable=False, index=True)
    mode = db.Column(db.String(30), nullable=False, default="personalized")
    duration_minutes = db.Column(db.Integer, nullable=False, default=60)
    total_marks = db.Column(db.Float, nullable=False, default=0)
    question_ids = db.Column(db.JSON, nullable=False, default=list)
    blueprint_id = db.Column(db.Integer, db.ForeignKey("exam_blueprints.id", ondelete="SET NULL"), nullable=True)
    status = db.Column(db.String(30), nullable=False, default="created")
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)


class MockExamAttempt(db.Model):
    __tablename__ = "mock_exam_attempts"
    id = db.Column(db.Integer, primary_key=True)
    mock_exam_id = db.Column(db.Integer, db.ForeignKey("mock_exams.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    started_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    submitted_at = db.Column(db.DateTime, nullable=True)
    elapsed_seconds = db.Column(db.Integer, nullable=False, default=0)
    score = db.Column(db.Float, nullable=True)
    status = db.Column(db.String(30), nullable=False, default="in_progress")
    answers = db.Column(db.JSON, nullable=False, default=dict)
    autosave_version = db.Column(db.Integer, nullable=False, default=0)


class ReadinessSnapshot(db.Model):
    __tablename__ = "readiness_snapshots"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    unit_id = db.Column(db.Integer, db.ForeignKey("units.id", ondelete="CASCADE"), nullable=False, index=True)
    readiness_score = db.Column(db.Float, nullable=False)
    confidence = db.Column(db.Float, nullable=False, default=0.0)
    evidence = db.Column(db.JSON, nullable=False, default=dict)
    gaps = db.Column(db.JSON, nullable=False, default=list)
    limitations = db.Column(db.JSON, nullable=False, default=list)
    calculated_at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)


class AcademicDebt(db.Model):
    __tablename__ = "academic_debt"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    topic_id = db.Column(db.Integer, db.ForeignKey("topics.id", ondelete="CASCADE"), nullable=False, index=True)
    debt_score = db.Column(db.Float, nullable=False, default=0.0)
    missed_minutes = db.Column(db.Integer, nullable=False, default=0)
    missed_activities = db.Column(db.Integer, nullable=False, default=0)
    recovery_priority = db.Column(db.Float, nullable=False, default=0.0)
    status = db.Column(db.String(30), nullable=False, default="open")
    updated_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    __table_args__ = (db.UniqueConstraint("user_id", "topic_id", name="uq_academic_debt_user_topic"),)


class ConfidenceCalibration(db.Model):
    __tablename__ = "confidence_calibration"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    topic_id = db.Column(db.Integer, db.ForeignKey("topics.id", ondelete="CASCADE"), nullable=True, index=True)
    predicted_score = db.Column(db.Float, nullable=False)
    observed_score = db.Column(db.Float, nullable=False)
    bias = db.Column(db.Float, nullable=False)
    sample_count = db.Column(db.Integer, nullable=False, default=1)
    calculated_at = db.Column(db.DateTime, default=utcnow, nullable=False)


class WhatIfScenario(db.Model):
    __tablename__ = "what_if_scenarios"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name = db.Column(db.String(160), nullable=False)
    assumptions = db.Column(db.JSON, nullable=False, default=dict)
    baseline = db.Column(db.JSON, nullable=False, default=dict)
    projection = db.Column(db.JSON, nullable=False, default=dict)
    limitations = db.Column(db.JSON, nullable=False, default=list)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)


class CurriculumGap(db.Model):
    __tablename__ = "curriculum_gaps"
    id = db.Column(db.Integer, primary_key=True)
    unit_id = db.Column(db.Integer, db.ForeignKey("units.id", ondelete="CASCADE"), nullable=False, index=True)
    topic_id = db.Column(db.Integer, db.ForeignKey("topics.id", ondelete="CASCADE"), nullable=True, index=True)
    gap_type = db.Column(db.String(50), nullable=False)
    description = db.Column(db.Text, nullable=False)
    evidence = db.Column(db.JSON, nullable=False, default=dict)
    severity = db.Column(db.Float, nullable=False, default=0.5)
    status = db.Column(db.String(30), nullable=False, default="open")
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)


class ResourceQuality(db.Model):
    __tablename__ = "resource_quality"
    id = db.Column(db.Integer, primary_key=True)
    artifact_id = db.Column(db.Integer, db.ForeignKey("content_artifacts.id", ondelete="CASCADE"), nullable=False, index=True)
    coverage_score = db.Column(db.Float, nullable=False, default=0.0)
    extraction_quality = db.Column(db.Float, nullable=False, default=0.0)
    learner_utility = db.Column(db.Float, nullable=False, default=0.0)
    citation_quality = db.Column(db.Float, nullable=False, default=0.0)
    quality_score = db.Column(db.Float, nullable=False, default=0.0)
    evidence = db.Column(db.JSON, nullable=False, default=dict)
    calculated_at = db.Column(db.DateTime, default=utcnow, nullable=False)


class PilotParticipant(db.Model):
    """A student's explicit, withdrawable consent to take part in the learning-impact pilot."""
    __tablename__ = "pilot_participants"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    cohort = db.Column(db.String(20), nullable=False, default="pilot")        # "pilot" (uses StudyPulse) or "control"
    consent_version = db.Column(db.String(20), nullable=False)
    consented_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    withdrawn_at = db.Column(db.DateTime, nullable=True)


class ExamResult(db.Model):
    """The student's REAL exam result for a unit, with StudyPulse's state frozen at that moment so the
    predictions can later be compared with what actually happened."""
    __tablename__ = "exam_results"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    unit_id = db.Column(db.Integer, db.ForeignKey("units.id", ondelete="CASCADE"), nullable=False, index=True)
    score_percent = db.Column(db.Float, nullable=False)
    sat_on = db.Column(db.Date, nullable=False)
    recorded_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    # --- frozen at recording time ---
    readiness_before = db.Column(db.Float, nullable=True)
    readiness_low = db.Column(db.Float, nullable=True)
    readiness_high = db.Column(db.Float, nullable=True)
    mean_mastery_before = db.Column(db.Float, nullable=True)
    risk_level_before = db.Column(db.String(12), nullable=True)
    study_minutes = db.Column(db.Integer, nullable=True)
    quizzes_taken = db.Column(db.Integer, nullable=True)
    completion_rate = db.Column(db.Float, nullable=True)
    readiness_first = db.Column(db.Float, nullable=True)       # earliest readiness snapshot, for learning gain
    prediction_source = db.Column(db.String(24), nullable=True)  # "snapshot_before_exam" or "computed_when_recorded"
    __table_args__ = (db.UniqueConstraint("user_id", "unit_id", name="uq_exam_result_user_unit"),)


class PilotComparisonScore(db.Model):
    """An anonymous score from the comparison group (students who do not use StudyPulse), entered by an admin
    from the lecturer's marks. It has no link to any user."""
    __tablename__ = "pilot_comparison_scores"
    id = db.Column(db.Integer, primary_key=True)
    label = db.Column(db.String(40), nullable=False, default="comparison")
    score_percent = db.Column(db.Float, nullable=False)
    pretest_percent = db.Column(db.Float, nullable=True)
    added_at = db.Column(db.DateTime, default=utcnow, nullable=False)


class PilotSurvey(db.Model):
    """Five 1-to-5 ratings from a participating student, and an optional comment."""
    __tablename__ = "pilot_surveys"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    useful = db.Column(db.Integer, nullable=False)
    clear_plan = db.Column(db.Integer, nullable=False)
    trust_predictions = db.Column(db.Integer, nullable=False)
    easy_to_use = db.Column(db.Integer, nullable=False)
    would_recommend = db.Column(db.Integer, nullable=False)
    comment = db.Column(db.String(500), nullable=True)
    updated_at = db.Column(db.DateTime, default=utcnow, nullable=False)

"""StudyPulse V13 academic intelligence foundation."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "20261006_02"
down_revision = "20261006_01"
branch_labels = None
depends_on = None

TABLES = {
"programs": [
("id", sa.Integer(), True, None), ("institution_name", sa.String(180), False, None), ("name", sa.String(180), False, None), ("code", sa.String(80), False, None), ("level", sa.String(60), False, None), ("metadata_json", sa.JSON(), False, None), ("created_at", sa.DateTime(), False, None)],
"academic_objectives": [("id",sa.Integer(),True,None),("unit_id",sa.Integer(),False,"units.id"),("title",sa.String(220),False,None),("description",sa.Text(),False,None),("source_type",sa.String(40),False,None),("source_id",sa.Integer(),False,None),("confidence",sa.Float(),False,None),("status",sa.String(30),False,None),("created_at",sa.DateTime(),False,None)],
"concepts": [("id",sa.Integer(),True,None),("topic_id",sa.Integer(),False,"topics.id"),("concept_key",sa.String(180),False,None),("title",sa.String(220),False,None),("description",sa.Text(),False,None),("importance",sa.Float(),False,None),("created_at",sa.DateTime(),False,None)],
"concept_edges": [("id",sa.Integer(),True,None),("from_concept_id",sa.Integer(),False,"concepts.id"),("to_concept_id",sa.Integer(),False,"concepts.id"),("relation",sa.String(40),False,None),("weight",sa.Float(),False,None),("provenance_id",sa.Integer(),False,None),("confidence",sa.Float(),False,None)],
"learner_states": [("id",sa.Integer(),True,None),("user_id",sa.Integer(),False,"users.id"),("topic_id",sa.Integer(),False,"topics.id"),("mastery_estimate",sa.Float(),False,None),("uncertainty",sa.Float(),False,None),("retention_estimate",sa.Float(),False,None),("confidence_bias",sa.Float(),False,None),("recent_accuracy",sa.Float(),False,None),("recent_speed",sa.Float(),False,None),("attempt_count",sa.Integer(),False,None),("correct_count",sa.Integer(),False,None),("last_evidence_at",sa.DateTime(),False,None),("model_version",sa.String(40),False,None),("updated_at",sa.DateTime(),False,None)],
"session_events": [("id",sa.Integer(),True,None),("user_id",sa.Integer(),False,"users.id"),("schedule_entry_id",sa.Integer(),False,"schedule_entries.id"),("event_type",sa.String(40),False,None),("occurred_at",sa.DateTime(),False,None),("elapsed_seconds",sa.Integer(),False,None),("payload",sa.JSON(),False,None)],
"activity_recommendations": [("id",sa.Integer(),True,None),("user_id",sa.Integer(),False,"users.id"),("topic_id",sa.Integer(),False,"topics.id"),("activity_type",sa.String(50),False,None),("source_id",sa.Integer(),False,None),("objective",sa.Text(),False,None),("success_criteria",sa.Text(),False,None),("rationale",sa.JSON(),False,None),("priority_decision_id",sa.Integer(),False,"priority_decisions.id"),("estimated_minutes",sa.Integer(),False,None),("status",sa.String(30),False,None),("created_at",sa.DateTime(),False,None)],
"content_artifacts": [("id",sa.Integer(),True,None),("owner_id",sa.Integer(),False,"users.id"),("topic_id",sa.Integer(),False,"topics.id"),("document_upload_id",sa.Integer(),False,"pdf_uploads.id"),("artifact_type",sa.String(50),False,None),("title",sa.String(255),False,None),("status",sa.String(30),False,None),("visibility",sa.String(30),False,None),("checksum",sa.String(128),False,None),("mime_type",sa.String(120),False,None),("metadata_json",sa.JSON(),False,None),("created_at",sa.DateTime(),False,None)],
"content_chunks": [("id",sa.Integer(),True,None),("artifact_id",sa.Integer(),False,"content_artifacts.id"),("page_number",sa.Integer(),False,None),("section",sa.String(255),False,None),("paragraph_index",sa.Integer(),False,None),("content",sa.Text(),False,None),("content_hash",sa.String(128),False,None),("extraction_method",sa.String(50),False,None),("extraction_confidence",sa.Float(),False,None),("metadata_json",sa.JSON(),False,None)],
"provenance_records": [("id",sa.Integer(),True,None),("artifact_id",sa.Integer(),False,"content_artifacts.id"),("source_type",sa.String(50),False,None),("source_id",sa.Integer(),False,None),("source_locator",sa.String(500),False,None),("excerpt",sa.Text(),False,None),("status",sa.String(30),False,None),("confidence",sa.Float(),False,None),("metadata_json",sa.JSON(),False,None),("created_at",sa.DateTime(),False,None)],
"exam_blueprints": [("id",sa.Integer(),True,None),("unit_id",sa.Integer(),False,"units.id"),("source_count",sa.Integer(),False,None),("date_from",sa.Date(),False,None),("date_to",sa.Date(),False,None),("observed_evidence",sa.JSON(),False,None),("inferred_patterns",sa.JSON(),False,None),("confidence",sa.Float(),False,None),("limitations",sa.JSON(),False,None),("version",sa.String(30),False,None),("created_at",sa.DateTime(),False,None)],
"question_provenance": [("id",sa.Integer(),True,None),("question_id",sa.Integer(),False,"questions.id"),("provenance_type",sa.String(40),False,None),("artifact_id",sa.Integer(),False,"content_artifacts.id"),("source_locator",sa.String(500),False,None),("source_excerpt",sa.Text(),False,None),("authenticity",sa.String(30),False,None),("copyright_status",sa.String(40),False,None),("permissions",sa.JSON(),False,None),("confidence",sa.Float(),False,None),("created_at",sa.DateTime(),False,None)],
"mock_exams": [("id",sa.Integer(),True,None),("user_id",sa.Integer(),False,"users.id"),("unit_id",sa.Integer(),False,"units.id"),("mode",sa.String(30),False,None),("duration_minutes",sa.Integer(),False,None),("total_marks",sa.Float(),False,None),("question_ids",sa.JSON(),False,None),("blueprint_id",sa.Integer(),False,"exam_blueprints.id"),("status",sa.String(30),False,None),("created_at",sa.DateTime(),False,None)],
"mock_exam_attempts": [("id",sa.Integer(),True,None),("mock_exam_id",sa.Integer(),False,"mock_exams.id"),("user_id",sa.Integer(),False,"users.id"),("started_at",sa.DateTime(),False,None),("submitted_at",sa.DateTime(),False,None),("elapsed_seconds",sa.Integer(),False,None),("score",sa.Float(),False,None),("status",sa.String(30),False,None),("answers",sa.JSON(),False,None),("autosave_version",sa.Integer(),False,None)],
"readiness_snapshots": [("id",sa.Integer(),True,None),("user_id",sa.Integer(),False,"users.id"),("unit_id",sa.Integer(),False,"units.id"),("readiness_score",sa.Float(),False,None),("confidence",sa.Float(),False,None),("evidence",sa.JSON(),False,None),("gaps",sa.JSON(),False,None),("limitations",sa.JSON(),False,None),("calculated_at",sa.DateTime(),False,None)],
"academic_debt": [("id",sa.Integer(),True,None),("user_id",sa.Integer(),False,"users.id"),("topic_id",sa.Integer(),False,"topics.id"),("debt_score",sa.Float(),False,None),("missed_minutes",sa.Integer(),False,None),("missed_activities",sa.Integer(),False,None),("recovery_priority",sa.Float(),False,None),("status",sa.String(30),False,None),("updated_at",sa.DateTime(),False,None)],
"confidence_calibration": [("id",sa.Integer(),True,None),("user_id",sa.Integer(),False,"users.id"),("topic_id",sa.Integer(),False,"topics.id"),("predicted_score",sa.Float(),False,None),("observed_score",sa.Float(),False,None),("bias",sa.Float(),False,None),("sample_count",sa.Integer(),False,None),("calculated_at",sa.DateTime(),False,None)],
"what_if_scenarios": [("id",sa.Integer(),True,None),("user_id",sa.Integer(),False,"users.id"),("name",sa.String(160),False,None),("assumptions",sa.JSON(),False,None),("baseline",sa.JSON(),False,None),("projection",sa.JSON(),False,None),("limitations",sa.JSON(),False,None),("created_at",sa.DateTime(),False,None)],
"curriculum_gaps": [("id",sa.Integer(),True,None),("unit_id",sa.Integer(),False,"units.id"),("topic_id",sa.Integer(),False,"topics.id"),("gap_type",sa.String(50),False,None),("description",sa.Text(),False,None),("evidence",sa.JSON(),False,None),("severity",sa.Float(),False,None),("status",sa.String(30),False,None),("created_at",sa.DateTime(),False,None)],
"resource_quality": [("id",sa.Integer(),True,None),("artifact_id",sa.Integer(),False,"content_artifacts.id"),("coverage_score",sa.Float(),False,None),("extraction_quality",sa.Float(),False,None),("learner_utility",sa.Float(),False,None),("citation_quality",sa.Float(),False,None),("quality_score",sa.Float(),False,None),("evidence",sa.JSON(),False,None),("calculated_at",sa.DateTime(),False,None)],
}


def _fk(col, target):
    return sa.ForeignKey(target, ondelete="CASCADE")


def upgrade():
    bind = op.get_bind()
    existing = set(inspect(bind).get_table_names())
    optional = {
        ("programs", "institution_name"), ("programs", "code"), ("programs", "level"), ("programs", "metadata_json"),
        ("academic_objectives", "description"), ("academic_objectives", "source_id"),
        ("concepts", "description"), ("concept_edges", "provenance_id"),
        ("learner_states", "recent_accuracy"), ("learner_states", "recent_speed"), ("learner_states", "last_evidence_at"),
        ("session_events", "schedule_entry_id"), ("session_events", "elapsed_seconds"), ("activity_recommendations", "source_id"), ("activity_recommendations", "objective"), ("activity_recommendations", "success_criteria"), ("activity_recommendations", "rationale"), ("activity_recommendations", "priority_decision_id"),
        ("content_artifacts", "owner_id"), ("content_artifacts", "topic_id"), ("content_artifacts", "document_upload_id"), ("content_artifacts", "title"), ("content_artifacts", "checksum"), ("content_artifacts", "mime_type"), ("content_artifacts", "metadata_json"),
        ("content_chunks", "page_number"), ("content_chunks", "section"), ("content_chunks", "paragraph_index"), ("content_chunks", "content_hash"), ("content_chunks", "extraction_method"), ("content_chunks", "metadata_json"),
        ("provenance_records", "artifact_id"), ("provenance_records", "source_id"), ("provenance_records", "source_locator"), ("provenance_records", "excerpt"), ("provenance_records", "metadata_json"),
        ("exam_blueprints", "date_from"), ("exam_blueprints", "date_to"),
        ("question_provenance", "artifact_id"), ("question_provenance", "source_locator"), ("question_provenance", "source_excerpt"), ("question_provenance", "copyright_status"), ("question_provenance", "permissions"),
        ("mock_exams", "blueprint_id"), ("mock_exam_attempts", "submitted_at"), ("mock_exam_attempts", "score"),
        ("confidence_calibration", "topic_id"), ("curriculum_gaps", "topic_id"),
    }
    for table, cols in TABLES.items():
        if table in existing:
            continue
        args=[]
        for name, typ, pk, fk in cols:
            nullable = (not pk) and ((table, name) in optional)
            kwargs = {"primary_key": pk, "nullable": nullable}
            if name in {"confidence","importance","weight","uncertainty","retention_estimate","debt_score","missed_minutes","missed_activities","recovery_priority","coverage_score","extraction_quality","learner_utility","citation_quality","quality_score"}:
                kwargs["server_default"] = "0"
            if name in {"source_count","sample_count","attempt_count","correct_count","autosave_version","duration_minutes","estimated_minutes"}:
                kwargs["server_default"] = "0"
            if name in {"status","source_type","model_version","visibility","artifact_type","mode","event_type","relation","activity_type","gap_type","provenance_type","authenticity"}:
                pass
            args.append(sa.Column(name, typ, sa.ForeignKey(fk, ondelete="CASCADE") if fk else None, **kwargs))
        op.create_table(table, *args)
    # Nullable relationships need to be relaxed on the relevant foreign keys;
    # SQLite accepts these directly, PostgreSQL uses the generated FK clauses.
    if "semesters" in existing:
        cols = {c["name"] for c in inspect(bind).get_columns("semesters")}
        if "program_id" not in cols:
            op.add_column("semesters", sa.Column("program_id", sa.Integer(), nullable=True))
            op.create_foreign_key("fk_semesters_program_id", "semesters", "programs", ["program_id"], ["id"], ondelete="SET NULL")
            op.create_index("ix_semesters_program_id", "semesters", ["program_id"])

    for table, columns in {
        "concept_edges":["from_concept_id","to_concept_id"],
        "content_artifacts":["owner_id","topic_id","document_upload_id"],
        "provenance_records":["artifact_id"],
        "question_provenance":["artifact_id"],
        "mock_exams":["blueprint_id"],
        "session_events":["schedule_entry_id"],
        "activity_recommendations":["priority_decision_id"],
        "confidence_calibration":["topic_id"],
        "curriculum_gaps":["topic_id"],
    }.items():
        pass
    # Indexes are created separately to make repeated deployments idempotent.
    for table, cols in {
        "academic_objectives":["unit_id"], "concepts":["topic_id"], "concept_edges":["from_concept_id","to_concept_id"],
        "learner_states":["user_id","topic_id"], "session_events":["user_id","schedule_entry_id","event_type","occurred_at"],
        "activity_recommendations":["user_id","topic_id"], "content_artifacts":["owner_id","topic_id","document_upload_id","checksum"],
        "content_chunks":["artifact_id","content_hash"], "provenance_records":["artifact_id"], "exam_blueprints":["unit_id"],
        "question_provenance":["question_id","artifact_id"], "mock_exams":["user_id","unit_id"],
        "mock_exam_attempts":["mock_exam_id","user_id"], "readiness_snapshots":["user_id","unit_id","calculated_at"],
        "academic_debt":["user_id","topic_id"], "confidence_calibration":["user_id","topic_id"],
        "what_if_scenarios":["user_id"], "curriculum_gaps":["unit_id","topic_id"], "resource_quality":["artifact_id"],
    }.items():
        for col in cols:
            name=f"ix_{table}_{col}"
            if name not in {i["name"] for i in inspect(op.get_bind()).get_indexes(table)}:
                op.create_index(name, table, [col])
    for table, cols, name in [
        ("concepts",["topic_id","concept_key"],"uq_concept_topic_key"),
        ("concept_edges",["from_concept_id","to_concept_id","relation"],"uq_concept_edge"),
        ("learner_states",["user_id","topic_id"],"uq_learner_state_user_topic"),
        ("academic_debt",["user_id","topic_id"],"uq_academic_debt_user_topic"),
    ]:
        _insp = inspect(op.get_bind())
        have = {u["name"] for u in _insp.get_unique_constraints(table)} | {i["name"] for i in _insp.get_indexes(table)}
        if name not in have:
            op.create_unique_constraint(name, table, cols)


def downgrade():
    for table in reversed(list(TABLES)):
        op.execute(f'DROP TABLE IF EXISTS "{table}" CASCADE')

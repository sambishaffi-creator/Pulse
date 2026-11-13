"""Learning core v2 (mastery detail, scheduling rationale), grader alternatives, concept-edge evidence,
AI opt-out, and the pilot tables (consent + real exam results). Idempotent."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "20261111_01"
down_revision = "20261010_02"
branch_labels = None
depends_on = None

NEW_COLUMNS = [
    ("learner_states", sa.Column("mastery_detail", sa.JSON(), nullable=True)),
    ("schedule_entries", sa.Column("scheduling_rationale", sa.JSON(), nullable=True)),
    ("questions", sa.Column("alternative_answers", sa.JSON(), nullable=True)),
    ("concept_edges", sa.Column("evidence", sa.JSON(), nullable=True)),
    ("users", sa.Column("ai_processing_opt_out", sa.Boolean(), nullable=False, server_default=sa.false())),
]


def _has_table(name):
    return name in inspect(op.get_bind()).get_table_names()


def _cols(table):
    return {c["name"] for c in inspect(op.get_bind()).get_columns(table)}


def upgrade():
    for table, column in NEW_COLUMNS:
        if _has_table(table) and column.name not in _cols(table):
            op.add_column(table, column)
    if not _has_table("pilot_participants"):
        op.create_table(
            "pilot_participants",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True, index=True),
            sa.Column("cohort", sa.String(20), nullable=False, server_default="pilot"),
            sa.Column("consent_version", sa.String(20), nullable=False),
            sa.Column("consented_at", sa.DateTime(), nullable=False),
            sa.Column("withdrawn_at", sa.DateTime(), nullable=True),
        )
    if not _has_table("exam_results"):
        op.create_table(
            "exam_results",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("unit_id", sa.Integer(), sa.ForeignKey("units.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("score_percent", sa.Float(), nullable=False),
            sa.Column("sat_on", sa.Date(), nullable=False),
            sa.Column("recorded_at", sa.DateTime(), nullable=False),
            sa.Column("readiness_before", sa.Float()), sa.Column("readiness_low", sa.Float()), sa.Column("readiness_high", sa.Float()),
            sa.Column("mean_mastery_before", sa.Float()), sa.Column("risk_level_before", sa.String(12)),
            sa.Column("study_minutes", sa.Integer()), sa.Column("quizzes_taken", sa.Integer()),
            sa.Column("completion_rate", sa.Float()), sa.Column("readiness_first", sa.Float()),
            sa.UniqueConstraint("user_id", "unit_id", name="uq_exam_result_user_unit"),
        )


def downgrade():
    for table in ("exam_results", "pilot_participants"):
        if _has_table(table):
            op.drop_table(table)
    for table, column in reversed(NEW_COLUMNS):
        if _has_table(table) and column.name in _cols(table):
            op.drop_column(table, column.name)

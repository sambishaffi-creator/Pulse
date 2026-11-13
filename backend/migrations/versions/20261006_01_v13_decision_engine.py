"""V13 decision engine persistence.

Revision ID: 20261006_01
Revises:
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "20261006_01"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    inspector = inspect(op.get_bind())
    existing = set(inspector.get_table_names())
    if "users" not in existing:
        # Fresh database: build the full schema from the models, then stop.
        from app.extensions import db
        import app.models  # noqa: F401
        try:
            import app.feature_models  # noqa: F401
        except ImportError:
            pass
        db.metadata.create_all(bind=op.get_bind())
        return
    if "evidence_events" in existing and "priority_decisions" in existing and "misconceptions" in existing:
        return
    op.create_table(
        "evidence_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("topic_id", sa.Integer(), sa.ForeignKey("topics.id", ondelete="CASCADE"), nullable=True),
        sa.Column("unit_id", sa.Integer(), sa.ForeignKey("units.id", ondelete="CASCADE"), nullable=True),
        sa.Column("event_type", sa.String(length=50), nullable=False),
        sa.Column("source_type", sa.String(length=50), nullable=False, server_default="system"),
        sa.Column("source_id", sa.Integer(), nullable=True),
        sa.Column("value", sa.Float(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=True),
        sa.Column("occurred_at", sa.DateTime(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_evidence_events_user_id", "evidence_events", ["user_id"])
    op.create_index("ix_evidence_events_topic_id", "evidence_events", ["topic_id"])
    op.create_index("ix_evidence_events_unit_id", "evidence_events", ["unit_id"])
    op.create_index("ix_evidence_events_event_type", "evidence_events", ["event_type"])
    op.create_index("ix_evidence_events_occurred_at", "evidence_events", ["occurred_at"])

    op.create_table(
        "priority_decisions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("topic_id", sa.Integer(), sa.ForeignKey("topics.id", ondelete="CASCADE"), nullable=False),
        sa.Column("unit_id", sa.Integer(), sa.ForeignKey("units.id", ondelete="CASCADE"), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("level", sa.String(length=20), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("reasons", sa.JSON(), nullable=False),
        sa.Column("recommended_action", sa.String(length=80), nullable=False),
        sa.Column("expected_benefit", sa.Text(), nullable=True),
        sa.Column("estimated_minutes", sa.Integer(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0"),
        sa.Column("engine_version", sa.String(length=30), nullable=False, server_default="v13.0"),
        sa.Column("calculated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_priority_decisions_user_id", "priority_decisions", ["user_id"])
    op.create_index("ix_priority_decisions_topic_id", "priority_decisions", ["topic_id"])
    op.create_index("ix_priority_decisions_unit_id", "priority_decisions", ["unit_id"])
    op.create_index("ix_priority_decisions_level", "priority_decisions", ["level"])
    op.create_index("ix_priority_decisions_calculated_at", "priority_decisions", ["calculated_at"])

    op.create_table(
        "misconceptions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("topic_id", sa.Integer(), sa.ForeignKey("topics.id", ondelete="CASCADE"), nullable=False),
        sa.Column("concept_key", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("evidence_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("severity", sa.Float(), nullable=False, server_default="0.5"),
        sa.Column("last_seen_at", sa.DateTime(), nullable=False),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.UniqueConstraint("user_id", "topic_id", "concept_key", name="uq_misconception_user_topic_key"),
    )
    op.create_index("ix_misconceptions_user_id", "misconceptions", ["user_id"])
    op.create_index("ix_misconceptions_topic_id", "misconceptions", ["topic_id"])


def downgrade():
    inspector = inspect(op.get_bind())
    existing = set(inspector.get_table_names())
    if "misconceptions" in existing:
        for name in ("ix_misconceptions_topic_id", "ix_misconceptions_user_id"):
            if name in {i["name"] for i in inspect(op.get_bind()).get_indexes("misconceptions")}:
                op.drop_index(name, table_name="misconceptions")
        op.drop_table("misconceptions")
    if "priority_decisions" in existing:
        for name in ("ix_priority_decisions_calculated_at", "ix_priority_decisions_level", "ix_priority_decisions_unit_id", "ix_priority_decisions_topic_id", "ix_priority_decisions_user_id"):
            if name in {i["name"] for i in inspect(op.get_bind()).get_indexes("priority_decisions")}:
                op.drop_index(name, table_name="priority_decisions")
        op.drop_table("priority_decisions")
    if "evidence_events" in existing:
        for name in ("ix_evidence_events_occurred_at", "ix_evidence_events_event_type", "ix_evidence_events_unit_id", "ix_evidence_events_topic_id", "ix_evidence_events_user_id"):
            if name in {i["name"] for i in inspect(op.get_bind()).get_indexes("evidence_events")}:
                op.drop_index(name, table_name="evidence_events")
        op.drop_table("evidence_events")

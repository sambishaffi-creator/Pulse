"""Pilot: where each exam-day prediction came from, and the five-question survey. Idempotent."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "20261114_01"
down_revision = "20261113_01"
branch_labels = None
depends_on = None


def upgrade():
    insp = inspect(op.get_bind())
    tables = insp.get_table_names()
    if "exam_results" in tables and "prediction_source" not in {c["name"] for c in insp.get_columns("exam_results")}:
        op.add_column("exam_results", sa.Column("prediction_source", sa.String(24), nullable=True))
    if "pilot_surveys" not in tables:
        op.create_table(
            "pilot_surveys",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True, index=True),
            sa.Column("useful", sa.Integer(), nullable=False), sa.Column("clear_plan", sa.Integer(), nullable=False),
            sa.Column("trust_predictions", sa.Integer(), nullable=False), sa.Column("easy_to_use", sa.Integer(), nullable=False),
            sa.Column("would_recommend", sa.Integer(), nullable=False), sa.Column("comment", sa.String(500), nullable=True),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
        )


def downgrade():
    insp = inspect(op.get_bind())
    if "pilot_surveys" in insp.get_table_names():
        op.drop_table("pilot_surveys")
    if "exam_results" in insp.get_table_names() and "prediction_source" in {c["name"] for c in insp.get_columns("exam_results")}:
        op.drop_column("exam_results", "prediction_source")

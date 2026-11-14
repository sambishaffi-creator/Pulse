"""Pilot comparison-group scores (anonymous, entered by an admin). Idempotent."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "20261113_01"
down_revision = "20261112_01"
branch_labels = None
depends_on = None


def upgrade():
    if "pilot_comparison_scores" not in inspect(op.get_bind()).get_table_names():
        op.create_table(
            "pilot_comparison_scores",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("label", sa.String(40), nullable=False, server_default="comparison"),
            sa.Column("score_percent", sa.Float(), nullable=False),
            sa.Column("pretest_percent", sa.Float(), nullable=True),
            sa.Column("added_at", sa.DateTime(), nullable=False),
        )


def downgrade():
    if "pilot_comparison_scores" in inspect(op.get_bind()).get_table_names():
        op.drop_table("pilot_comparison_scores")

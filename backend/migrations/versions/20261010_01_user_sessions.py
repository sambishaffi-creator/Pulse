"""Per-device sessions so one device can be signed out without ending the others."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "20261010_01"
down_revision = "20261006_02"
branch_labels = None
depends_on = None


def upgrade():
    if "user_sessions" in inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "user_sessions",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("last_seen", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("user_agent", sa.String(255), nullable=True),
        sa.Column("ip", sa.String(45), nullable=True),
    )
    op.create_index("ix_user_sessions_user_id", "user_sessions", ["user_id"])
    op.create_index("ix_user_sessions_expires_at", "user_sessions", ["expires_at"])


def downgrade():
    op.execute('DROP TABLE IF EXISTS "user_sessions" CASCADE')

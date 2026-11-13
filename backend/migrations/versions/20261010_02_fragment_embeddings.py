"""Store passage embeddings for meaning-based search."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "20261010_02"
down_revision = "20261010_01"
branch_labels = None
depends_on = None


def _columns():
    return {c["name"] for c in inspect(op.get_bind()).get_columns("source_fragments")}


def upgrade():
    cols = _columns()
    if "embedding" not in cols:
        op.add_column("source_fragments", sa.Column("embedding", sa.JSON(), nullable=True))
    if "embedding_model" not in cols:
        op.add_column("source_fragments", sa.Column("embedding_model", sa.String(80), nullable=True))


def downgrade():
    cols = _columns()
    if "embedding_model" in cols:
        op.drop_column("source_fragments", "embedding_model")
    if "embedding" in cols:
        op.drop_column("source_fragments", "embedding")

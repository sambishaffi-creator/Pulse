"""Questions can carry a marking rubric (descriptive answers). Idempotent."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "20261112_01"
down_revision = "20261111_01"
branch_labels = None
depends_on = None


def _cols():
    insp = inspect(op.get_bind())
    return {c["name"] for c in insp.get_columns("questions")} if "questions" in insp.get_table_names() else None


def upgrade():
    cols = _cols()
    if cols is not None and "rubric" not in cols:
        op.add_column("questions", sa.Column("rubric", sa.JSON(), nullable=True))


def downgrade():
    cols = _cols()
    if cols is not None and "rubric" in cols:
        op.drop_column("questions", "rubric")

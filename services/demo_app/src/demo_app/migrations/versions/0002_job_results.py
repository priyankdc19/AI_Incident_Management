"""Store processing job results.

Revision ID: 0002
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("processing_jobs", sa.Column("result", JSONB, nullable=True))


def downgrade() -> None:
    op.drop_column("processing_jobs", "result")

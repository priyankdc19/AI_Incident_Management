"""Initial schema.

Revision ID: 0001
"""

from datetime import datetime

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def _created_at(name: str = "created_at") -> sa.Column[datetime]:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    op.create_table(
        "companies",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("sector", sa.String(100), nullable=False),
        sa.Column("country", sa.String(2), nullable=False),
    )
    op.create_table(
        "financial_records",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("company_id", sa.Integer, sa.ForeignKey("companies.id"), nullable=False),
        sa.Column("period_end", sa.Date, nullable=False),
        sa.Column("revenue", sa.Numeric(16, 2), nullable=False),
        sa.Column("net_income", sa.Numeric(16, 2), nullable=False),
        sa.Column("total_assets", sa.Numeric(16, 2), nullable=False),
        sa.Column("total_liabilities", sa.Numeric(16, 2), nullable=False),
        sa.Column("cash", sa.Numeric(16, 2), nullable=False),
    )
    op.create_index(
        "ix_financial_records_company_period", "financial_records", ["company_id", "period_end"]
    )
    op.create_table(
        "accounts",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("company_id", sa.Integer, sa.ForeignKey("companies.id"), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("balance", sa.Numeric(16, 2), nullable=False),
    )
    op.create_table(
        "transactions",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("account_id", sa.Integer, nullable=False),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        _created_at(),
    )
    op.create_index("ix_transactions_account_created", "transactions", ["account_id", "created_at"])
    op.create_table(
        "processing_jobs",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("job_type", sa.String(20), nullable=False),
        sa.Column("company_id", sa.Integer, sa.ForeignKey("companies.id"), nullable=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("config_version_id", sa.Integer, nullable=True),
        _created_at(),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_processing_jobs_status", "processing_jobs", ["status"])
    op.create_table(
        "worker_config_versions",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("config", JSONB, nullable=False),
        sa.Column("known_good", sa.Boolean, nullable=False),
        sa.Column("created_by", sa.String(64), nullable=False),
        _created_at(),
    )
    op.create_table(
        "feature_flags",
        sa.Column("name", sa.String(64), primary_key=True),
        sa.Column("enabled", sa.Boolean, nullable=False),
        sa.Column("description", sa.String(200), nullable=False),
        _created_at("updated_at"),
    )
    op.create_table(
        "service_config",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("value", sa.String(200), nullable=False),
        _created_at("updated_at"),
    )
    op.create_table(
        "change_events",
        sa.Column("id", sa.Integer, primary_key=True),
        _created_at("occurred_at"),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("description", sa.String(300), nullable=False),
        sa.Column("actor", sa.String(64), nullable=False),
    )
    op.create_index("ix_change_events_occurred_at", "change_events", ["occurred_at"])


def downgrade() -> None:
    for table in (
        "change_events",
        "service_config",
        "feature_flags",
        "worker_config_versions",
        "processing_jobs",
        "transactions",
        "accounts",
        "financial_records",
        "companies",
    ):
        op.drop_table(table)

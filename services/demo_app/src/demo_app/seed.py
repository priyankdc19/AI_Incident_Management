"""Deterministic seed data. The same sizes and seed always produce the same rows.

Companies and financial records come from Faker; accounts and the large transactions table are
generated in SQL from arithmetic on the row number, so two million rows load fast and reproducibly.
"""

import random
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from faker import Faker
from sqlalchemy import Connection, Engine, func, insert, select, text

from demo_app.models import (
    TRANSACTIONS_INDEX,
    Company,
    FeatureFlag,
    FinancialRecord,
    WorkerConfigVersion,
)

SECTORS = ("Banking", "Insurance", "Retail", "Energy", "Technology", "Healthcare", "Logistics")
QUARTER_ENDS = ((3, 31), (6, 30), (9, 30), (12, 31))

# name -> (enabled by default, description). Names are neutral product names.
FEATURE_FLAGS = {
    "conn_reuse_v2": (False, "Reuse database connections across requests (v2)"),
    "fx_rounding_v2": (False, "Banker's rounding for FX quotes (v2)"),
    "fx_cached_rates": (False, "Serve FX quotes from cached rates"),
    "new_statement_layout": (True, "New account statement layout"),
    "beta_dashboard_widgets": (False, "Beta widgets on the customer dashboard"),
    "async_audit_export": (True, "Export audit records asynchronously"),
    "extended_session_timeout": (False, "Longer customer web sessions"),
    "compact_json_responses": (True, "Omit null fields in JSON responses"),
}

DEFAULT_WORKER_CONFIG = {
    "batch_size": 50,
    "ratio_precision": 4,
    "settlement_currency": "USD",
    "lookback_quarters": 4,
}

TABLES = (
    "change_events, service_config, feature_flags, worker_config_versions, processing_jobs, "
    "transactions, accounts, financial_records, companies"
)


@dataclass(frozen=True)
class SeedSizes:
    companies: int = 100
    records_per_company: int = 50
    accounts: int = 10_000
    transactions: int = 2_000_000


def _quarter_end(index: int) -> date:
    year = 2014 + index // 4
    month, day = QUARTER_ENDS[index % 4]
    return date(year, month, day)


def _money(rng: random.Random, low: int, high: int) -> Decimal:
    return Decimal(rng.randint(low * 100, high * 100)) / 100


def _seed_companies(conn: Connection, sizes: SeedSizes, seed: int) -> None:
    fake = Faker()
    fake.seed_instance(seed)
    rng = random.Random(seed)  # noqa: S311 - reproducible test data, not security
    companies = [
        {
            "name": fake.company(),
            "sector": rng.choice(SECTORS),
            "country": fake.country_code(),
        }
        for _ in range(sizes.companies)
    ]
    conn.execute(insert(Company), companies)
    records = []
    for company_id in range(1, sizes.companies + 1):
        for quarter in range(sizes.records_per_company):
            revenue = _money(rng, 1_000_000, 500_000_000)
            assets = _money(rng, 5_000_000, 2_000_000_000)
            records.append(
                {
                    "company_id": company_id,
                    "period_end": _quarter_end(quarter),
                    "revenue": revenue,
                    "net_income": (revenue * Decimal(rng.randint(-10, 25)) / 100).quantize(
                        Decimal("0.01")
                    ),
                    "total_assets": assets,
                    "total_liabilities": (assets * Decimal(rng.randint(20, 90)) / 100).quantize(
                        Decimal("0.01")
                    ),
                    "cash": _money(rng, 100_000, 50_000_000),
                }
            )
    conn.execute(insert(FinancialRecord), records)


def _seed_accounts_and_transactions(conn: Connection, sizes: SeedSizes) -> None:
    conn.execute(
        text(
            """
            INSERT INTO accounts (company_id, currency, balance)
            SELECT (i % :companies) + 1,
                   (ARRAY['USD', 'EUR', 'GBP', 'CHF', 'JPY'])[((i / :companies) % 5) + 1],
                   10000 + (i * 7919 % 1000000) / 100.0
            FROM generate_series(1, :accounts) AS i
            ORDER BY i
            """
        ),
        {"companies": sizes.companies, "accounts": sizes.accounts},
    )
    # Loading without the index and building it afterwards is much faster than maintaining it.
    conn.execute(text(f"DROP INDEX IF EXISTS {TRANSACTIONS_INDEX}"))
    conn.execute(
        text(
            """
            INSERT INTO transactions (account_id, amount, kind, created_at)
            SELECT (i * 7919) % :accounts + 1,
                   (i * 104729) % 500000 / 100.0 + 1,
                   CASE WHEN i % 2 = 0 THEN 'debit' ELSE 'credit' END,
                   TIMESTAMPTZ '2026-12-01 00:00:00+00' - i * INTERVAL '15 seconds'
            FROM generate_series(1::bigint, :transactions) AS i
            """
        ),
        {"accounts": sizes.accounts, "transactions": sizes.transactions},
    )
    conn.execute(
        text(f"CREATE INDEX {TRANSACTIONS_INDEX} ON transactions (account_id, created_at)")
    )


def _seed_reference_data(conn: Connection) -> None:
    conn.execute(
        insert(FeatureFlag),
        [
            {"name": name, "enabled": enabled, "description": description}
            for name, (enabled, description) in FEATURE_FLAGS.items()
        ],
    )
    conn.execute(
        insert(WorkerConfigVersion).values(
            config=DEFAULT_WORKER_CONFIG, known_good=True, created_by="initial-deploy"
        )
    )


def seed(engine: Engine, sizes: SeedSizes, seed: int = 42, reset: bool = False) -> bool:
    """Load seed data. Returns False if data already exists and `reset` is not set."""
    with engine.begin() as conn:
        if reset:
            conn.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
        elif conn.execute(select(func.count()).select_from(Company)).scalar_one() > 0:
            return False
        _seed_companies(conn, sizes, seed)
        _seed_accounts_and_transactions(conn, sizes)
        _seed_reference_data(conn)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text("ANALYZE"))
    return True

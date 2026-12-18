from typing import Any

from sqlalchemy import Engine, text

from demo_app.seed import SeedSizes, seed

SIZES = SeedSizes(companies=5, records_per_company=2, accounts=20, transactions=500)

SNAPSHOT_QUERY = text(
    """
    SELECT
        (SELECT count(*) FROM companies) AS companies,
        (SELECT count(*) FROM financial_records) AS records,
        (SELECT count(*) FROM accounts) AS accounts,
        (SELECT count(*) FROM transactions) AS transactions,
        (SELECT name FROM companies ORDER BY id LIMIT 1) AS first_company,
        (SELECT sum(revenue) FROM financial_records) AS revenue_total,
        (SELECT sum(balance) FROM accounts) AS balance_total,
        (SELECT sum(amount) FROM transactions) AS amount_total
    """
)


def _snapshot(engine: Engine) -> dict[str, Any]:
    with engine.connect() as conn:
        return dict(conn.execute(SNAPSHOT_QUERY).one()._mapping)


def test_seed_is_deterministic_and_skips_existing_data(
    engine: Engine, small_sizes: SeedSizes
) -> None:
    try:
        assert seed(engine, SIZES, reset=True)
        first = _snapshot(engine)
        assert seed(engine, SIZES) is False
        assert seed(engine, SIZES, reset=True)
        second = _snapshot(engine)
        assert first == second
        assert (first["companies"], first["records"], first["accounts"]) == (5, 10, 20)
        assert first["transactions"] == 500
    finally:
        seed(engine, small_sizes, reset=True)


def test_different_seed_gives_different_companies(engine: Engine, small_sizes: SeedSizes) -> None:
    try:
        seed(engine, SIZES, seed=1, reset=True)
        first = _snapshot(engine)["first_company"]
        seed(engine, SIZES, seed=2, reset=True)
        second = _snapshot(engine)["first_company"]
        assert first != second
    finally:
        seed(engine, small_sizes, reset=True)

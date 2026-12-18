"""Fixtures: a throwaway `demo_app_test` database with small seed data, and an API client."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Engine, create_engine, text

from demo_app.__main__ import migrate
from demo_app.app import create_app
from demo_app.seed import FEATURE_FLAGS, SeedSizes, seed
from demo_app.settings import Settings

TEST_DATABASE = "demo_app_test"
ADMIN_KEY = "test-admin-key"
SMALL_SIZES = SeedSizes(companies=10, records_per_company=4, accounts=50, transactions=5_000)


@pytest.fixture(scope="session")
def settings() -> Settings:
    return Settings(
        demo_db_name=TEST_DATABASE,
        demo_admin_api_key=SecretStr(ADMIN_KEY),
        db_pool_size=5,
        db_pool_timeout=1.0,
        db_statement_timeout_ms=5_000,
        config_refresh_seconds=0.5,
    )


@pytest.fixture(scope="session")
def engine(settings: Settings) -> Iterator[Engine]:
    server = create_engine(settings.database_url("postgres"), isolation_level="AUTOCOMMIT")
    with server.connect() as conn:
        conn.execute(text("DROP DATABASE IF EXISTS demo_app_test WITH (FORCE)"))
        conn.execute(text("CREATE DATABASE demo_app_test"))
    migrate(settings.database_url())
    engine = create_engine(settings.database_url())
    seed(engine, SMALL_SIZES)
    yield engine
    engine.dispose()
    with server.connect() as conn:
        conn.execute(text("DROP DATABASE IF EXISTS demo_app_test WITH (FORCE)"))
    server.dispose()


@pytest.fixture
def client(settings: Settings, engine: Engine) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as test_client:
        yield test_client


@pytest.fixture
def reset_runtime_state(engine: Engine) -> Iterator[None]:
    """Undo config, flag, worker-config and job changes a test made."""
    yield
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM service_config"))
        conn.execute(text("DELETE FROM processing_jobs"))
        conn.execute(text("DELETE FROM worker_config_versions WHERE id > 1"))
        conn.execute(text("UPDATE worker_config_versions SET known_good = true WHERE id = 1"))
        for name, (enabled, _) in FEATURE_FLAGS.items():
            conn.execute(
                text("UPDATE feature_flags SET enabled = :enabled WHERE name = :name"),
                {"enabled": enabled, "name": name},
            )


@pytest.fixture
def small_sizes() -> SeedSizes:
    return SMALL_SIZES


@pytest.fixture
def admin_headers() -> dict[str, str]:
    return {"X-Admin-Key": ADMIN_KEY, "X-Actor": "test-suite"}

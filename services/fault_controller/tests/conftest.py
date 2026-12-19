"""Fixtures: throwaway demo and ground-truth databases with test-only roles, fakes, a client."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Engine, create_engine, text

from demo_app.__main__ import migrate
from demo_app.admin_ops import RECREATABLE_INDEXES
from demo_app.seed import FEATURE_FLAGS, SeedSizes, seed
from fault_controller.app import create_app
from fault_controller.controller import FaultController
from fault_controller.fakes import FakeDocker, FakeFx, FakeTraffic
from fault_controller.ground_truth import RunStore, create_store, setup_database
from fault_controller.settings import Settings
from fault_controller.targets import DemoDatabase, SessionLock, Targets

FAULT_KEY = "test-fault-key"
OPS_KEY = "test-ops-key"
TEST_DATABASES = ("fault_demo_test", "fault_gt_test")
TEST_ROLES = (
    "test_fault_controller",
    "test_eval_runner",
    "test_incidentpilot_app",
    "test_reporting",
)
SMALL_SIZES = SeedSizes(companies=5, records_per_company=4, accounts=25, transactions=2_000)


@pytest.fixture(scope="session")
def settings() -> Settings:
    return Settings(
        fault_controller_api_key=SecretStr(FAULT_KEY),
        sandbox_ops_api_key=SecretStr(OPS_KEY),
        demo_db_name="fault_demo_test",
        ground_truth_db_name="fault_gt_test",
        fault_controller_db_user="test_fault_controller",
        fault_controller_db_password=SecretStr("test-controller-pw"),
        eval_runner_db_user="test_eval_runner",
        eval_runner_db_password=SecretStr("test-eval-pw"),
        incidentpilot_db_user="test_incidentpilot_app",
        incidentpilot_db_password=SecretStr("test-incidentpilot-pw"),
        reporting_db_user="test_reporting",
        reporting_db_password=SecretStr("test-reporting-pw"),
        max_in_flight_requests=32,
        worker_concurrency=2,
    )


@pytest.fixture(scope="session")
def admin_engines(settings: Settings) -> Iterator[tuple[Engine, Engine]]:
    """Superuser engines on the demo and ground-truth test databases."""
    server = create_engine(settings.admin_url("postgres"), isolation_level="AUTOCOMMIT")

    def drop_all() -> None:
        with server.connect() as conn:
            for database in TEST_DATABASES:
                conn.execute(text(f"DROP DATABASE IF EXISTS {database} WITH (FORCE)"))
            for role in TEST_ROLES:
                conn.execute(text(f"DROP ROLE IF EXISTS {role}"))

    drop_all()
    with server.connect() as conn:
        for database in TEST_DATABASES:
            conn.execute(text(f"CREATE DATABASE {database}"))
    migrate(settings.admin_url(settings.demo_db_name))
    demo = create_engine(settings.admin_url(settings.demo_db_name))
    seed(demo, SMALL_SIZES)
    setup_database(settings)
    ground_truth = create_engine(settings.admin_url(settings.ground_truth_db_name))
    yield demo, ground_truth
    demo.dispose()
    ground_truth.dispose()
    drop_all()
    server.dispose()


@pytest.fixture(scope="session")
def demo_engine(admin_engines: tuple[Engine, Engine]) -> Engine:
    return admin_engines[0]


@pytest.fixture(scope="session")
def ground_truth_engine(admin_engines: tuple[Engine, Engine]) -> Engine:
    return admin_engines[1]


@pytest.fixture(scope="session")
def store(settings: Settings, admin_engines: tuple[Engine, Engine]) -> RunStore:
    return create_store(settings)


@pytest.fixture
def docker() -> FakeDocker:
    return FakeDocker()


@pytest.fixture
def fx() -> FakeFx:
    return FakeFx()


@pytest.fixture
def traffic() -> FakeTraffic:
    return FakeTraffic()


@pytest.fixture
def lock(settings: Settings) -> Iterator[SessionLock]:
    session_lock = SessionLock(settings)
    yield session_lock
    session_lock.release()


@pytest.fixture
def targets(
    settings: Settings,
    docker: FakeDocker,
    fx: FakeFx,
    traffic: FakeTraffic,
    lock: SessionLock,
    demo_engine: Engine,
) -> Targets:
    return Targets(
        docker=docker,
        fx=fx,
        demo_db=DemoDatabase(settings),
        lock=lock,
        traffic=traffic,
        healthy_concurrency_limit=settings.max_in_flight_requests,
        healthy_worker_concurrency=settings.worker_concurrency,
    )


@pytest.fixture(autouse=True)
def reset_state(request: pytest.FixtureRequest) -> Iterator[None]:
    """Undo every runtime change and forget every run after a database-backed test."""
    yield
    if "admin_engines" not in request.fixturenames:
        return
    demo, ground_truth = request.getfixturevalue("admin_engines")
    with demo.begin() as conn:
        conn.execute(text("DELETE FROM service_config"))
        conn.execute(text("DELETE FROM change_events"))
        conn.execute(
            text("DELETE FROM transactions WHERE id > :seeded"),
            {"seeded": SMALL_SIZES.transactions},
        )
        conn.execute(text("DELETE FROM worker_config_versions WHERE id > 1"))
        conn.execute(text("UPDATE worker_config_versions SET known_good = true WHERE id = 1"))
        for name, (enabled, _) in FEATURE_FLAGS.items():
            conn.execute(
                text("UPDATE feature_flags SET enabled = :enabled WHERE name = :name"),
                {"enabled": enabled, "name": name},
            )
    with demo.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        for name, definition in RECREATABLE_INDEXES.items():
            conn.execute(text(f"CREATE INDEX IF NOT EXISTS {name} ON {definition}"))
    with ground_truth.begin() as conn:
        conn.execute(text("TRUNCATE ground_truth.fault_runs"))


@pytest.fixture
def controller(store: RunStore, targets: Targets) -> FaultController:
    return FaultController(store, targets, auto_revert_seconds=900)


@pytest.fixture
def client(settings: Settings, controller: FaultController) -> Iterator[TestClient]:
    with TestClient(create_app(settings, controller)) as test_client:
        yield test_client


@pytest.fixture
def fault_headers() -> dict[str, str]:
    return {"X-API-Key": FAULT_KEY}


@pytest.fixture
def ops_headers() -> dict[str, str]:
    return {"X-API-Key": OPS_KEY}

import threading
import time
from collections.abc import Iterator

import psycopg
import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import Engine, text

from demo_app.app import create_app
from demo_app.db import Database
from demo_app.deps import REUSE_EVERY_N_REQUESTS
from demo_app.seed import FEATURE_FLAGS
from demo_app.settings import Settings

BLOCKER_ROLE = "demo_test_blocker"
BLOCKER_PASSWORD = "blocker-test-password"  # noqa: S105 - throwaway role in the test database


pytestmark = pytest.mark.usefixtures("reset_runtime_state")


def _db(client: TestClient) -> Database:
    db: Database = client.app.state.db  # type: ignore[attr-defined]
    return db


def _change_count(engine: Engine) -> int:
    with engine.connect() as conn:
        return int(conn.execute(text("SELECT count(*) FROM change_events")).scalar_one())


ADMIN_CALLS = [
    ("GET", "/admin/config", None),
    ("PUT", "/admin/config/db-pool", {"pool_size": 3}),
    ("PUT", "/admin/config/concurrency-limit", {"limit": 8}),
    ("PUT", "/admin/flags/fx_cached_rates", {"enabled": True}),
    ("POST", "/admin/worker-config/restore", None),
    ("PUT", "/admin/worker/concurrency", {"concurrency": 1}),
    ("POST", "/admin/indexes/ix_transactions_account_created/recreate", None),
    ("POST", "/admin/sessions/1/terminate", None),
]


@pytest.mark.parametrize(("method", "path", "body"), ADMIN_CALLS)
@pytest.mark.parametrize("headers", [{}, {"X-Admin-Key": "wrong"}])
def test_admin_requires_key(
    client: TestClient,
    method: str,
    path: str,
    body: dict[str, object] | None,
    headers: dict[str, str],
) -> None:
    assert client.request(method, path, json=body, headers=headers).status_code == 401


def test_read_config(client: TestClient, admin_headers: dict[str, str]) -> None:
    config = client.get("/admin/config", headers=admin_headers).json()
    assert config["db_pool_size"] == 5
    assert config["worker_concurrency"] == 2
    assert config["feature_flags"] == {
        name: enabled for name, (enabled, _) in FEATURE_FLAGS.items()
    }
    assert config["worker_config"]["version"] == 1
    assert config["worker_config"]["known_good"] is True


def test_pool_size_applies_now_and_survives_restart(
    client: TestClient, admin_headers: dict[str, str], settings: Settings, engine: Engine
) -> None:
    before = _change_count(engine)
    response = client.put("/admin/config/db-pool", json={"pool_size": 3}, headers=admin_headers)
    assert response.json()["db_pool_size"] == 3
    assert _db(client).pool_size == 3
    assert _change_count(engine) == before + 1
    with TestClient(create_app(settings)) as restarted:
        assert _db(restarted).pool_size == 3


def test_concurrency_limit_applies_now_and_is_recorded(
    client: TestClient, admin_headers: dict[str, str], engine: Engine
) -> None:
    before = _change_count(engine)
    response = client.put(
        "/admin/config/concurrency-limit", json={"limit": 8}, headers=admin_headers
    )
    assert response.json()["max_in_flight_requests"] == 8
    assert client.app.state.config.max_in_flight_requests == 8  # type: ignore[attr-defined]
    assert _change_count(engine) == before + 1
    assert "http_requests_in_flight_limit 8.0" in client.get("/metrics").text


@pytest.mark.parametrize("limit", [0, 129])
def test_concurrency_limit_rejects_out_of_range(
    client: TestClient, admin_headers: dict[str, str], limit: int
) -> None:
    response = client.put(
        "/admin/config/concurrency-limit", json={"limit": limit}, headers=admin_headers
    )
    assert response.status_code == 422


@pytest.mark.parametrize("pool_size", [0, 51])
def test_pool_size_rejects_out_of_range(
    client: TestClient, admin_headers: dict[str, str], pool_size: int
) -> None:
    response = client.put(
        "/admin/config/db-pool", json={"pool_size": pool_size}, headers=admin_headers
    )
    assert response.status_code == 422


def test_exhausted_pool_returns_503(client: TestClient, admin_headers: dict[str, str]) -> None:
    client.put("/admin/config/db-pool", json={"pool_size": 1}, headers=admin_headers)
    db = _db(client)
    db.hold_connection()
    try:
        assert client.get("/api/companies").status_code == 503
        # Admin work uses its own pool, so a fix can still be applied.
        assert client.get("/admin/config", headers=admin_headers).status_code == 200
    finally:
        db.release_held()
    assert client.get("/api/companies").status_code == 200


def test_connection_reuse_flag_holds_connections_until_switched_off(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    db = _db(client)
    client.put("/admin/flags/conn_reuse_v2", json={"enabled": True}, headers=admin_headers)
    for _ in range(REUSE_EVERY_N_REQUESTS * 2):
        client.get("/api/companies", params={"limit": 1})
    assert db.held_count() == 2
    assert db.engine.pool.checkedout() == 2  # type: ignore[attr-defined]
    client.put("/admin/flags/conn_reuse_v2", json={"enabled": False}, headers=admin_headers)
    assert db.held_count() == 0
    assert db.engine.pool.checkedout() == 0  # type: ignore[attr-defined]


def test_a_connection_got_after_reuse_is_switched_off_is_not_held(client: TestClient) -> None:
    # A request decides to hold a connection, waits for the pool, and gets one only after the
    # flag was switched off and the held connections released. It must not keep that one.
    db = _db(client)
    db.hold_connection(lambda: False)
    assert db.held_count() == 0
    assert db.engine.pool.checkedout() == 0  # type: ignore[attr-defined]


def test_flag_change_recorded_with_actor(
    client: TestClient, admin_headers: dict[str, str], engine: Engine
) -> None:
    response = client.put(
        "/admin/flags/fx_cached_rates", json={"enabled": True}, headers=admin_headers
    )
    assert response.json()["feature_flags"]["fx_cached_rates"] is True
    with engine.connect() as conn:
        latest = conn.execute(
            text("SELECT kind, description, actor FROM change_events ORDER BY id DESC LIMIT 1")
        ).one()
    assert latest.kind == "flag_change"
    assert latest.description == "feature flag fx_cached_rates set on"
    assert latest.actor == "test-suite"


def test_unknown_flag(client: TestClient, admin_headers: dict[str, str]) -> None:
    response = client.put("/admin/flags/nope", json={"enabled": True}, headers=admin_headers)
    assert response.status_code == 404


def test_direct_database_change_is_picked_up(client: TestClient, engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO service_config (key, value) VALUES ('db_pool_size', '2')"))
    deadline = time.monotonic() + 5
    while _db(client).pool_size != 2 and time.monotonic() < deadline:
        time.sleep(0.1)
    assert _db(client).pool_size == 2


def test_restore_worker_config(
    client: TestClient, admin_headers: dict[str, str], engine: Engine
) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO worker_config_versions (config, known_good, created_by) "
                """VALUES ('{"batch_size": -1}', false, 'deploy')"""
            )
        )
    restored = client.post("/admin/worker-config/restore", headers=admin_headers)
    assert restored.json() == {"changed": True}
    config = client.get("/admin/config", headers=admin_headers).json()["worker_config"]
    assert config["known_good"] is True
    assert config["config"]["batch_size"] == 50
    again = client.post("/admin/worker-config/restore", headers=admin_headers)
    assert again.json() == {"changed": False}


def test_restore_refused_without_known_good_config(
    client: TestClient, admin_headers: dict[str, str], engine: Engine
) -> None:
    with engine.begin() as conn:
        conn.execute(text("UPDATE worker_config_versions SET known_good = false"))
    try:
        response = client.post("/admin/worker-config/restore", headers=admin_headers)
        assert response.status_code == 409
    finally:
        with engine.begin() as conn:
            conn.execute(text("UPDATE worker_config_versions SET known_good = true WHERE id = 1"))


def test_worker_concurrency(client: TestClient, admin_headers: dict[str, str]) -> None:
    response = client.put(
        "/admin/worker/concurrency", json={"concurrency": 0}, headers=admin_headers
    )
    assert response.json()["worker_concurrency"] == 0
    too_high = client.put(
        "/admin/worker/concurrency", json={"concurrency": 9}, headers=admin_headers
    )
    assert too_high.status_code == 422


def test_recreate_index(client: TestClient, admin_headers: dict[str, str], engine: Engine) -> None:
    path = "/admin/indexes/ix_transactions_account_created/recreate"
    assert client.post(path, headers=admin_headers).json() == {"changed": False}
    with engine.begin() as conn:
        conn.execute(text("DROP INDEX ix_transactions_account_created"))
    assert client.post(path, headers=admin_headers).json() == {"changed": True}
    with engine.connect() as conn:
        exists = conn.execute(
            text("SELECT 1 FROM pg_indexes WHERE indexname = 'ix_transactions_account_created'")
        ).first()
    assert exists is not None


def test_recreate_unknown_index(client: TestClient, admin_headers: dict[str, str]) -> None:
    response = client.post("/admin/indexes/companies_pkey/recreate", headers=admin_headers)
    assert response.status_code == 404


@pytest.fixture
def blocker(settings: Settings, engine: Engine) -> Iterator[psycopg.Connection]:
    """A non-superuser session that holds a row lock on account 1."""
    with engine.begin() as conn:
        conn.execute(text(f"DROP ROLE IF EXISTS {BLOCKER_ROLE}"))
        conn.execute(text(f"CREATE ROLE {BLOCKER_ROLE} LOGIN PASSWORD '{BLOCKER_PASSWORD}'"))
        conn.execute(text(f"GRANT SELECT, UPDATE ON accounts TO {BLOCKER_ROLE}"))
    connection = psycopg.connect(
        host=settings.postgres_host,
        port=settings.postgres_port,
        dbname=settings.demo_db_name,
        user=BLOCKER_ROLE,
        password=BLOCKER_PASSWORD,
        application_name="reporting-batch",
    )
    connection.execute("SELECT id FROM accounts WHERE id = 1 FOR UPDATE")
    yield connection
    connection.close()
    with engine.begin() as conn:
        conn.execute(text(f"REVOKE ALL ON accounts FROM {BLOCKER_ROLE}"))
        conn.execute(text(f"DROP ROLE {BLOCKER_ROLE}"))


def _wait_until_blocking(engine: Engine, pid: int) -> None:
    query = text("SELECT count(*) FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid))")
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        with engine.connect() as conn:
            if conn.execute(query, {"pid": pid}).scalar_one() > 0:
                return
        time.sleep(0.1)
    raise AssertionError(f"session {pid} never blocked anything")


def test_terminate_blocking_session(
    client: TestClient,
    admin_headers: dict[str, str],
    engine: Engine,
    blocker: psycopg.Connection,
) -> None:
    results: list[Response] = []
    transfer = threading.Thread(
        target=lambda: results.append(
            client.post(
                "/api/transfers",
                json={"from_account_id": 1, "to_account_id": 6, "amount": "1.00"},
            )
        )
    )
    transfer.start()
    _wait_until_blocking(engine, blocker.info.backend_pid)

    response = client.post(
        f"/admin/sessions/{blocker.info.backend_pid}/terminate", headers=admin_headers
    )
    transfer.join(timeout=10)

    assert response.json() == {"changed": True}
    assert results[0].status_code == 200


def test_terminate_refuses_non_blocking_session(
    client: TestClient, admin_headers: dict[str, str], blocker: psycopg.Connection
) -> None:
    # The blocker holds a lock but nobody waits on it, so it is not blocking anything.
    response = client.post(
        f"/admin/sessions/{blocker.info.backend_pid}/terminate", headers=admin_headers
    )
    assert response.status_code == 409


def test_terminate_refuses_superuser_session(
    client: TestClient, admin_headers: dict[str, str], engine: Engine
) -> None:
    with engine.connect() as conn:
        pid = conn.execute(text("SELECT pg_backend_pid()")).scalar_one()
        response = client.post(f"/admin/sessions/{pid}/terminate", headers=admin_headers)
    assert response.status_code == 409

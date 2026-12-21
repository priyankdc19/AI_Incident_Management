"""The narrow channels into System A: Docker, the FX stub control, the demo database."""

import asyncio
import contextlib
import json
import random
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

import aiohttp
import httpx
import psycopg
from sqlalchemy import (
    Connection,
    NullPool,
    create_engine,
    delete,
    desc,
    func,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import insert

from demo_app.admin_ops import RECREATABLE_INDEXES
from demo_app.models import (
    Account,
    ChangeEvent,
    FeatureFlag,
    ServiceConfig,
    Transaction,
    WorkerConfigVersion,
)
from fault_controller.settings import Settings

DOCKER_TIMEOUT_SECONDS = 30.0
HTTP_TIMEOUT_SECONDS = 10.0
STOP_GRACE_SECONDS = 5
# Neutral names: sessions are visible in pg_stat_activity.
DEMO_DB_APPLICATION_NAME = "platform-ops"
LOCK_APPLICATION_NAME = "reporting-batch"
IMPORT_APPLICATION_NAME = "ledger-import"
BURST_MAX_IN_FLIGHT = 400


class ContainerNotFoundError(Exception):
    pass


class ContainerControl(Protocol):
    def stop(self, service: str) -> None: ...
    def start(self, service: str) -> None: ...
    def restart(self, service: str) -> None: ...


class FxControl(Protocol):
    def read(self) -> dict[str, float]: ...
    def write(self, delay_seconds: float, error_rate: float) -> None: ...


class LockControl(Protocol):
    def hold(self, first_id: int, last_id: int) -> int: ...
    def release(self) -> None: ...


class TrafficControl(Protocol):
    def request(self, method: str, path: str, body: dict[str, Any] | None) -> int: ...
    def start_burst(self, rate: float, seconds: float, accounts: int) -> None: ...
    def stop_burst(self) -> None: ...


class DockerApi:
    """Docker Engine API over the mounted socket, addressing containers by Compose service name."""

    def __init__(
        self, socket_path: str, project: str, transport: httpx.BaseTransport | None = None
    ):
        self._project = project
        self._client = httpx.Client(
            transport=transport or httpx.HTTPTransport(uds=socket_path),
            base_url="http://docker",
            timeout=DOCKER_TIMEOUT_SECONDS,
        )

    def _container_id(self, service: str) -> str:
        labels = [
            f"com.docker.compose.project={self._project}",
            f"com.docker.compose.service={service}",
        ]
        response = self._client.get(
            "/containers/json", params={"all": "true", "filters": json.dumps({"label": labels})}
        )
        response.raise_for_status()
        containers = response.json()
        if len(containers) != 1:
            raise ContainerNotFoundError(
                f"expected one container for {service}, found {len(containers)}"
            )
        return str(containers[0]["Id"])

    def _post(self, service: str, action: str, params: dict[str, int] | None = None) -> None:
        response = self._client.post(
            f"/containers/{self._container_id(service)}/{action}", params=params
        )
        if response.status_code != httpx.codes.NOT_MODIFIED:  # already in the wanted state
            response.raise_for_status()

    def stop(self, service: str) -> None:
        self._post(service, "stop", {"t": STOP_GRACE_SECONDS})

    def start(self, service: str) -> None:
        self._post(service, "start")

    def restart(self, service: str) -> None:
        self._post(service, "restart", {"t": STOP_GRACE_SECONDS})


class FxStubControl:
    """The FX stub's keyed control endpoint (delay and error rate)."""

    def __init__(
        self, base_url: str, control_key: str, transport: httpx.BaseTransport | None = None
    ):
        self._client = httpx.Client(
            transport=transport,
            base_url=base_url,
            headers={"X-Control-Key": control_key},
            timeout=HTTP_TIMEOUT_SECONDS,
        )

    def read(self) -> dict[str, float]:
        response = self._client.get("/control")
        response.raise_for_status()
        return {key: float(value) for key, value in response.json().items()}

    def write(self, delay_seconds: float, error_rate: float) -> None:
        body = {"delay_seconds": delay_seconds, "error_rate": error_rate}
        self._client.put("/control", json=body).raise_for_status()


class DemoDatabase:
    """Direct access to the demo app's runtime config and indexes. Writes record no change event.

    Connections are not pooled, so no controller session lingers in pg_stat_activity.
    """

    def __init__(self, settings: Settings) -> None:
        self._engine = create_engine(
            settings.admin_url(settings.demo_db_name),
            poolclass=NullPool,
            connect_args={"application_name": DEMO_DB_APPLICATION_NAME, "connect_timeout": 10},
        )

    def service_value(self, key: str) -> str | None:
        with self._engine.connect() as conn:
            query = select(ServiceConfig.value).where(ServiceConfig.key == key)
            return conn.execute(query).scalar_one_or_none()

    def set_service_value(self, key: str, value: str | None) -> None:
        """Set a runtime override; None removes it, so the app falls back to its startup default."""
        with self._engine.begin() as conn:
            if value is None:
                conn.execute(delete(ServiceConfig).where(ServiceConfig.key == key))
                return
            statement = insert(ServiceConfig).values(key=key, value=value)
            conn.execute(
                statement.on_conflict_do_update(
                    index_elements=[ServiceConfig.key],
                    set_={"value": statement.excluded.value, "updated_at": text("now()")},
                )
            )

    def flag(self, name: str) -> bool:
        with self._engine.connect() as conn:
            return bool(
                conn.execute(
                    select(FeatureFlag.enabled).where(FeatureFlag.name == name)
                ).scalar_one()
            )

    def set_flag(self, name: str, enabled: bool) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                update(FeatureFlag)
                .where(FeatureFlag.name == name)
                .values(enabled=enabled, updated_at=text("now()"))
            )

    def worker_config(self) -> dict[str, Any]:
        """The current (latest) worker config version."""
        with self._engine.connect() as conn:
            return _latest_worker_config(conn)

    def add_worker_config(self, config: dict[str, Any], known_good: bool, created_by: str) -> int:
        with self._engine.begin() as conn:
            statement = insert(WorkerConfigVersion).values(
                config=config, known_good=known_good, created_by=created_by
            )
            return int(conn.execute(statement.returning(WorkerConfigVersion.id)).scalar_one())

    def index_exists(self, name: str) -> bool:
        with self._engine.connect() as conn:
            query = text("SELECT 1 FROM pg_indexes WHERE indexname = :name")
            return conn.execute(query, {"name": name}).first() is not None

    def drop_index(self, name: str) -> None:
        if name not in RECREATABLE_INDEXES:
            raise ValueError(f"index {name} is not one the demo app can recreate")
        with self._engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.execute(text(f"DROP INDEX CONCURRENTLY IF EXISTS {name}"))

    def create_index(self, name: str) -> None:
        definition = RECREATABLE_INDEXES[name]
        with self._engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.execute(text(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON {definition}"))

    def account_count(self) -> int:
        with self._engine.connect() as conn:
            return int(conn.execute(select(func.count()).select_from(Account)).scalar_one())

    def record_change(self, kind: str, description: str, actor: str, occurred_at: datetime) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                insert(ChangeEvent).values(
                    kind=kind, description=description, actor=actor, occurred_at=occurred_at
                )
            )

    def insert_transactions(self, rows: list[dict[str, Any]]) -> list[int]:
        """Write ledger rows the way an upstream importer would."""
        with self._engine.begin() as conn:
            conn.execute(text(f"SET LOCAL application_name = '{IMPORT_APPLICATION_NAME}'"))
            ids = conn.execute(insert(Transaction).values(rows).returning(Transaction.id))
            return [int(row_id) for row_id in ids.scalars()]

    def delete_transactions(self, ids: list[int]) -> None:
        with self._engine.begin() as conn:
            conn.execute(delete(Transaction).where(Transaction.id.in_(ids)))


class SessionLock:
    """A plain client session that locks account rows and keeps its transaction open."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._connection: psycopg.Connection[Any] | None = None

    def hold(self, first_id: int, last_id: int) -> int:
        self.release()
        settings = self._settings
        connection = psycopg.connect(
            host=settings.postgres_host,
            port=settings.postgres_port,
            dbname=settings.demo_db_name,
            user=settings.reporting_db_user,
            password=settings.reporting_db_password.get_secret_value(),
            application_name=LOCK_APPLICATION_NAME,
            connect_timeout=10,
        )
        connection.execute(
            "SELECT id FROM accounts WHERE id BETWEEN %s AND %s FOR UPDATE", (first_id, last_id)
        )
        self._connection = connection
        return int(connection.info.backend_pid)

    def release(self) -> None:
        """Roll back and close. Also fine when the session was already ended from outside."""
        if self._connection is not None:
            self._connection.close()
            self._connection = None


class DemoApiTraffic:
    """Requests to the demo API: single calls for noise, and an open-loop burst that ends itself."""

    def __init__(self, base_url: str, transport: httpx.BaseTransport | None = None) -> None:
        self._base_url = base_url
        self._client = httpx.Client(
            base_url=base_url, timeout=HTTP_TIMEOUT_SECONDS, transport=transport
        )
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def request(self, method: str, path: str, body: dict[str, Any] | None) -> int:
        return self._client.request(method, path, json=body).status_code

    def start_burst(self, rate: float, seconds: float, accounts: int) -> None:
        self.stop_burst()
        self._stop.clear()
        self._thread = threading.Thread(
            target=lambda: asyncio.run(self._burst(rate, seconds, accounts)),
            name="traffic-burst",
            daemon=True,
        )
        self._thread.start()

    def stop_burst(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=HTTP_TIMEOUT_SECONDS + 5)
            self._thread = None

    async def _burst(self, rate: float, seconds: float, accounts: int) -> None:
        # aiohttp: async httpx tops out near 150-300 requests/s on one core (decision 32).
        rng = random.Random()  # noqa: S311 - traffic shape, not security
        connector = aiohttp.TCPConnector(limit=BURST_MAX_IN_FLIGHT)
        timeout = aiohttp.ClientTimeout(total=HTTP_TIMEOUT_SECONDS)
        async with aiohttp.ClientSession(
            base_url=self._base_url, connector=connector, timeout=timeout
        ) as session:
            in_flight: set[asyncio.Task[None]] = set()
            start = time.monotonic()
            sent = 0
            while not self._stop.is_set() and time.monotonic() - start < seconds:
                due = int((time.monotonic() - start) * rate) - sent
                for _ in range(due):
                    if len(in_flight) < BURST_MAX_IN_FLIGHT:
                        path = f"/api/accounts/{rng.randint(1, accounts)}/transactions"
                        task = asyncio.create_task(_get(session, path))
                        in_flight.add(task)
                        task.add_done_callback(in_flight.discard)
                sent += due
                await asyncio.sleep(0.01)
            for task in in_flight:
                task.cancel()
            await asyncio.gather(*in_flight, return_exceptions=True)


async def _get(session: aiohttp.ClientSession, path: str) -> None:
    # An overloaded API dropping requests is the point of a burst.
    with contextlib.suppress(aiohttp.ClientError, TimeoutError):
        async with session.get(path) as response:
            await response.read()


def _latest_worker_config(conn: Connection) -> dict[str, Any]:
    query = (
        select(WorkerConfigVersion.id, WorkerConfigVersion.config, WorkerConfigVersion.known_good)
        .order_by(desc(WorkerConfigVersion.id))
        .limit(1)
    )
    row = conn.execute(query).one()
    return {"version": row.id, "config": row.config, "known_good": row.known_good}


@dataclass
class Targets:
    docker: ContainerControl
    fx: FxControl
    demo_db: DemoDatabase
    lock: LockControl
    traffic: TrafficControl
    healthy_concurrency_limit: int
    healthy_worker_concurrency: int

"""The narrow channels into System A: Docker, the FX stub control, the demo database."""

import json
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
from sqlalchemy import Connection, NullPool, create_engine, delete, desc, select, text, update
from sqlalchemy.dialects.postgresql import insert

from demo_app.admin_ops import RECREATABLE_INDEXES
from demo_app.models import FeatureFlag, ServiceConfig, WorkerConfigVersion
from fault_controller.settings import Settings

DOCKER_TIMEOUT_SECONDS = 30.0
HTTP_TIMEOUT_SECONDS = 10.0
STOP_GRACE_SECONDS = 5
# Neutral name: sessions are visible in pg_stat_activity.
DEMO_DB_APPLICATION_NAME = "platform-ops"


class ContainerNotFoundError(Exception):
    pass


class ContainerControl(Protocol):
    def stop(self, service: str) -> None: ...
    def start(self, service: str) -> None: ...
    def restart(self, service: str) -> None: ...


class FxControl(Protocol):
    def read(self) -> dict[str, float]: ...
    def write(self, delay_seconds: float, error_rate: float) -> None: ...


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
    healthy_concurrency_limit: int
    healthy_worker_concurrency: int

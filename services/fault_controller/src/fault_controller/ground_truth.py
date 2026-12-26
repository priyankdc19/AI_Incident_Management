"""Ground truth: the record of every fault run, readable only by the controller and the evaluator.

Access is enforced by Postgres grants, not application code: the controller role owns the schema,
the evaluation runner role may only read it, and the IncidentPilot role gets nothing.
"""

from datetime import datetime
from enum import StrEnum
from typing import Any, LiteralString, cast
from uuid import UUID

import psycopg
from incident_catalog import AUDIT_DDL, Proposal
from psycopg.sql import SQL, Identifier, Literal
from pydantic import BaseModel
from sqlalchemy import (
    BigInteger,
    Column,
    Connection,
    DateTime,
    Engine,
    Index,
    MetaData,
    String,
    Table,
    Text,
    create_engine,
    insert,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.types import Uuid

from fault_controller.faults import FaultType
from fault_controller.settings import Settings

SCHEMA = "ground_truth"

metadata = MetaData(schema=SCHEMA)

fault_runs = Table(
    "fault_runs",
    metadata,
    Column("run_id", Uuid, primary_key=True),
    Column("fault_type", String(40), nullable=False),
    Column("seed", BigInteger, nullable=False),
    Column("params", JSONB, nullable=False),
    Column("noise_seed", BigInteger),
    Column("previous", JSONB, nullable=False),
    Column("started_at", DateTime(timezone=True), nullable=False),
    Column("ended_at", DateTime(timezone=True)),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    # Null only between insert and apply; a run that never got them was never applied.
    Column("expected_root_cause", Text),
    Column("expected_proposal", JSONB),
    Column("status", String(20), nullable=False),
    # Change events written with the run: the fault's own one and an earlier decoy, if any.
    Column("context", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    # At most one active fault at a time.
    Index(
        "ix_fault_runs_one_active",
        "status",
        unique=True,
        postgresql_where=text("status = 'active'"),
    ),
)


class RunStatus(StrEnum):
    ACTIVE = "active"
    REVERTED = "reverted"
    AUTO_REVERTED = "auto_reverted"


class FaultRun(BaseModel):
    run_id: UUID
    fault_type: FaultType
    seed: int
    params: dict[str, Any]
    noise_seed: int | None
    previous: dict[str, Any]
    started_at: datetime
    ended_at: datetime | None
    expires_at: datetime
    expected_root_cause: str | None = None
    expected_proposal: Proposal | None = None
    status: RunStatus
    context: dict[str, Any] = {}


class RunStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def insert(self, run: FaultRun) -> None:
        with self._engine.begin() as conn:
            conn.execute(insert(fault_runs).values(run.model_dump(mode="json")))

    def get(self, run_id: UUID) -> FaultRun | None:
        return next(iter(self._select(fault_runs.c.run_id == run_id)), None)

    def active(self) -> list[FaultRun]:
        return self._select(fault_runs.c.status == RunStatus.ACTIVE)

    def expired(self, now: datetime) -> list[FaultRun]:
        return self._select(
            (fault_runs.c.status == RunStatus.ACTIVE) & (fault_runs.c.expires_at <= now)
        )

    def update(self, run_id: UUID, **values: Any) -> None:
        with self._engine.begin() as conn:
            conn.execute(update(fault_runs).where(fault_runs.c.run_id == run_id).values(**values))

    def finish(self, run_id: UUID, status: RunStatus, ended_at: datetime) -> FaultRun:
        with self._engine.begin() as conn:
            row = conn.execute(
                update(fault_runs)
                .where(fault_runs.c.run_id == run_id)
                .values(status=status, ended_at=ended_at)
                .returning(*fault_runs.c)
            ).one()
        return FaultRun.model_validate(row._asdict())

    def _select(self, condition: Any) -> list[FaultRun]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(fault_runs).where(condition).order_by(fault_runs.c.started_at)
            )
            return [FaultRun.model_validate(row._asdict()) for row in rows]


def _ddl(conn: Connection, template: LiteralString, *parts: str | Literal) -> None:
    """Run DDL with quoted names and literals (strings are identifiers). Runs on the driver
    connection, whose errors do not echo the statement, so a password never reaches a log."""
    composed = SQL(template).format(*(Identifier(p) if isinstance(p, str) else p for p in parts))
    driver = cast(psycopg.Connection[Any], conn.connection.driver_connection)
    driver.execute(composed)


def _ensure_role(conn: Connection, user: str, password: str) -> None:
    if not password:
        raise ValueError(f"no password configured for database role {user}")
    exists = conn.execute(
        text("SELECT 1 FROM pg_roles WHERE rolname = :name"), {"name": user}
    ).first()
    if exists:
        _ddl(conn, "ALTER ROLE {} LOGIN PASSWORD {}", user, Literal(password))
    else:
        _ddl(conn, "CREATE ROLE {} LOGIN PASSWORD {}", user, Literal(password))


def setup_database(settings: Settings) -> None:
    """Create the roles, the schemas, the ground-truth table and the grants. Safe to run again."""
    controller, evaluator = settings.fault_controller_db_user, settings.eval_runner_db_user
    incidentpilot = settings.incidentpilot_db_user
    engine = create_engine(
        settings.admin_url(settings.ground_truth_db_name), isolation_level="AUTOCOMMIT"
    )
    with engine.connect() as conn:
        _ensure_role(conn, controller, settings.fault_controller_db_password.get_secret_value())
        _ensure_role(conn, evaluator, settings.eval_runner_db_password.get_secret_value())
        _ensure_role(conn, incidentpilot, settings.incidentpilot_db_password.get_secret_value())
        _ddl(
            conn,
            "GRANT CONNECT ON DATABASE {} TO {}, {}, {}",
            settings.ground_truth_db_name,
            controller,
            evaluator,
            incidentpilot,
        )
        _ddl(conn, "CREATE SCHEMA IF NOT EXISTS ground_truth AUTHORIZATION {}", controller)
        _ddl(conn, "REVOKE ALL ON SCHEMA ground_truth FROM PUBLIC")
        _ddl(conn, "SET ROLE {}", controller)
        metadata.create_all(conn)
        # Tables created before the context column existed.
        _ddl(
            conn,
            "ALTER TABLE ground_truth.fault_runs "
            "ADD COLUMN IF NOT EXISTS context JSONB NOT NULL DEFAULT '{{}}'::jsonb",
        )
        # Tables created while the expected answer was required at insert.
        _ddl(
            conn,
            "ALTER TABLE ground_truth.fault_runs ALTER COLUMN expected_root_cause DROP NOT NULL",
        )
        _ddl(
            conn, "ALTER TABLE ground_truth.fault_runs ALTER COLUMN expected_proposal DROP NOT NULL"
        )
        _ddl(conn, "RESET ROLE")
        _ddl(conn, "GRANT USAGE ON SCHEMA ground_truth TO {}", evaluator)
        _ddl(conn, "GRANT SELECT ON ALL TABLES IN SCHEMA ground_truth TO {}", evaluator)
        # IncidentPilot's own schema: workflow checkpoints and long-term memory (Phase 5).
        _ddl(conn, "CREATE SCHEMA IF NOT EXISTS workflow AUTHORIZATION {}", incidentpilot)
        # The audit log (Phase 6): owned by the admin, so IncidentPilot may add and read rows but
        # never change, delete or re-grant them.
        _ddl(conn, "CREATE SCHEMA IF NOT EXISTS audit")
        _ddl(conn, "REVOKE ALL ON SCHEMA audit FROM PUBLIC")
        _ddl(conn, "SET search_path TO audit")
        cast(psycopg.Connection[Any], conn.connection.driver_connection).execute(AUDIT_DDL)
        _ddl(conn, "RESET search_path")
        _ddl(conn, "GRANT USAGE ON SCHEMA audit TO {}, {}", incidentpilot, evaluator)
        _ddl(conn, "GRANT SELECT, INSERT ON audit.events TO {}", incidentpilot)
        _ddl(conn, "GRANT SELECT ON audit.events TO {}", evaluator)
    engine.dispose()
    _setup_demo_role(settings)


def _setup_demo_role(settings: Settings) -> None:
    """Demo database grants: the reporting login may read and lock account rows; IncidentPilot's
    role may read change events and session activity. Nothing else."""
    user = settings.reporting_db_user
    engine = create_engine(settings.admin_url(settings.demo_db_name), isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        _ensure_role(conn, user, settings.reporting_db_password.get_secret_value())
        _ddl(conn, "GRANT CONNECT ON DATABASE {} TO {}", settings.demo_db_name, user)
        _ddl(conn, "GRANT SELECT, UPDATE ON accounts TO {}", user)
        # IncidentPilot's platform MCP server: change history and session activity, read only.
        incidentpilot = settings.incidentpilot_db_user
        _ddl(conn, "GRANT CONNECT ON DATABASE {} TO {}", settings.demo_db_name, incidentpilot)
        _ddl(conn, "GRANT SELECT ON change_events TO {}", incidentpilot)
        _ddl(conn, "GRANT pg_read_all_stats TO {}", incidentpilot)
    engine.dispose()


def create_store(settings: Settings) -> RunStore:
    engine = create_engine(
        settings.ground_truth_url(),
        pool_size=2,
        pool_pre_ping=True,
        connect_args={"connect_timeout": 10},
    )
    return RunStore(engine)

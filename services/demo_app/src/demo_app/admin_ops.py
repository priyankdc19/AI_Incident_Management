"""Admin operations: exactly the remediation catalog actions, plus a config read.

Every change is written together with a `change_events` row and then applied to the running process.
All work goes through the control pool, so it still works when the request pool is exhausted.
"""

from typing import Any

from sqlalchemy import Connection, Row, desc, func, select, text, update
from sqlalchemy.dialects.postgresql import insert

from demo_app.db import Database
from demo_app.models import (
    FINANCIAL_RECORDS_INDEX,
    TRANSACTIONS_INDEX,
    ChangeEvent,
    FeatureFlag,
    ServiceConfig,
    WorkerConfigVersion,
)
from demo_app.runtime_config import (
    CONCURRENCY_LIMIT_KEY,
    POOL_SIZE_KEY,
    WORKER_CONCURRENCY_KEY,
    RuntimeConfig,
)

# Index definitions the admin API may recreate. SQL is built only from these constants.
RECREATABLE_INDEXES = {
    TRANSACTIONS_INDEX: "transactions (account_id, created_at)",
    FINANCIAL_RECORDS_INDEX: "financial_records (company_id, period_end)",
}

BLOCKING_SESSION_QUERY = text(
    """
    SELECT a.application_name
    FROM pg_stat_activity a
    JOIN pg_roles r ON r.rolname = a.usename
    WHERE a.pid = :pid
      AND a.backend_type = 'client backend'
      AND NOT r.rolsuper
      AND EXISTS (SELECT 1 FROM pg_stat_activity b WHERE :pid = ANY(pg_blocking_pids(b.pid)))
    """
)


class UnknownTargetError(Exception):
    pass


class ActionRefusedError(Exception):
    pass


def _record_change(conn: Connection, kind: str, description: str, actor: str) -> None:
    conn.execute(insert(ChangeEvent).values(kind=kind, description=description, actor=actor))


def _set_service_value(conn: Connection, key: str, value: str) -> None:
    statement = insert(ServiceConfig).values(key=key, value=value)
    conn.execute(
        statement.on_conflict_do_update(
            index_elements=[ServiceConfig.key],
            set_={"value": statement.excluded.value, "updated_at": func.now()},
        )
    )


def _current_worker_config(conn: Connection) -> Row[int, dict[str, Any], bool] | None:
    columns = (WorkerConfigVersion.id, WorkerConfigVersion.config, WorkerConfigVersion.known_good)
    query = select(*columns).order_by(desc(WorkerConfigVersion.id)).limit(1)
    return conn.execute(query).first()


def read_config(db: Database, config: RuntimeConfig) -> dict[str, Any]:
    with db.control_engine.connect() as conn:
        worker = _current_worker_config(conn)
    return {
        "db_pool_size": config.db_pool_size,
        "db_pool_timeout_seconds": config.db_pool_timeout,
        "max_in_flight_requests": config.max_in_flight_requests,
        "worker_concurrency": config.worker_concurrency,
        "feature_flags": config.flags(),
        "worker_config": {
            "version": worker.id if worker else None,
            "known_good": worker.known_good if worker else None,
            "config": worker.config if worker else None,
        },
    }


def set_db_pool_size(db: Database, config: RuntimeConfig, pool_size: int, actor: str) -> None:
    with db.control_engine.begin() as conn:
        _set_service_value(conn, POOL_SIZE_KEY, str(pool_size))
        _record_change(conn, "config_change", f"config update: db_pool_size={pool_size}", actor)
    config.refresh()


def set_api_concurrency_limit(db: Database, config: RuntimeConfig, limit: int, actor: str) -> None:
    with db.control_engine.begin() as conn:
        _set_service_value(conn, CONCURRENCY_LIMIT_KEY, str(limit))
        _record_change(
            conn, "config_change", f"config update: max_in_flight_requests={limit}", actor
        )
    config.refresh()


def set_worker_concurrency(
    db: Database, config: RuntimeConfig, concurrency: int, actor: str
) -> None:
    with db.control_engine.begin() as conn:
        _set_service_value(conn, WORKER_CONCURRENCY_KEY, str(concurrency))
        _record_change(
            conn, "config_change", f"config update: worker_concurrency={concurrency}", actor
        )
    config.refresh()


def set_feature_flag(
    db: Database, config: RuntimeConfig, name: str, enabled: bool, actor: str
) -> None:
    with db.control_engine.begin() as conn:
        result = conn.execute(
            update(FeatureFlag)
            .where(FeatureFlag.name == name)
            .values(enabled=enabled, updated_at=func.now())
        )
        if result.rowcount == 0:
            raise UnknownTargetError(f"unknown feature flag {name}")
        state = "on" if enabled else "off"
        _record_change(conn, "flag_change", f"feature flag {name} set {state}", actor)
    config.refresh()


def restore_worker_config(db: Database, actor: str) -> bool:
    """Make the latest known-good worker config current again. Returns False if it already is."""
    with db.control_engine.begin() as conn:
        current = _current_worker_config(conn)
        if current is not None and current.known_good:
            return False
        good_query = (
            select(WorkerConfigVersion.id, WorkerConfigVersion.config)
            .where(WorkerConfigVersion.known_good)
            .order_by(desc(WorkerConfigVersion.id))
            .limit(1)
        )
        good = conn.execute(good_query).first()
        if good is None:
            raise ActionRefusedError("no known-good worker config exists")
        conn.execute(
            insert(WorkerConfigVersion).values(
                config=good.config, known_good=True, created_by=actor
            )
        )
        _record_change(
            conn, "worker_config_change", f"worker config restored from version {good.id}", actor
        )
    return True


def recreate_index(db: Database, name: str, actor: str) -> bool:
    """Build an allowlisted index if it is missing. Returns False if it already exists."""
    definition = RECREATABLE_INDEXES.get(name)
    if definition is None:
        raise UnknownTargetError(f"unknown index {name}")
    engine = db.control_engine.execution_options(isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        exists = conn.execute(
            text("SELECT 1 FROM pg_indexes WHERE indexname = :name"), {"name": name}
        ).first()
        if exists:
            return False
        # Building an index on a large table can exceed the normal statement timeout.
        conn.execute(text("SET statement_timeout = 0"))
        try:
            conn.execute(text(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON {definition}"))
        finally:
            conn.execute(text("RESET statement_timeout"))
        _record_change(conn, "index_change", f"index {name} created", actor)
    return True


def terminate_blocking_session(db: Database, pid: int, actor: str) -> None:
    """End a client session only if it is blocking others and is not a superuser session."""
    with db.control_engine.begin() as conn:
        row = conn.execute(BLOCKING_SESSION_QUERY, {"pid": pid}).first()
        if row is None:
            raise ActionRefusedError(f"session {pid} is not a terminable blocking session")
        conn.execute(text("SELECT pg_terminate_backend(:pid)"), {"pid": pid})
        _record_change(
            conn,
            "session_terminated",
            f"database session {pid} ({row.application_name or 'unnamed'}) terminated",
            actor,
        )

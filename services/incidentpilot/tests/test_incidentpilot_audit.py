"""The audit log writer on the real Postgres, in a throwaway schema built from the shared table
definition. The real `audit` schema's privileges are tested with the database setup step
(fault controller tests)."""

from collections.abc import Iterator

import pytest
from incident_catalog import AUDIT_DDL
from psycopg import Connection, errors
from psycopg.rows import DictRow
from psycopg_pool import ConnectionPool

from incidentpilot.harness.audit import AuditEntry, PostgresAuditLog
from incidentpilot.workflow.checkpoint import pool
from incidentpilot.workflow.settings import WorkflowSettings

Pool = ConnectionPool[Connection[DictRow]]


@pytest.fixture
def connections(postgres_settings: WorkflowSettings) -> Iterator[Pool]:
    # several statements in one go: a plain connection, the pool prepares every statement
    with Connection.connect(postgres_settings.conninfo(), autocommit=True) as conn:
        conn.execute(AUDIT_DDL)
    connections = pool(postgres_settings, size=2)
    yield connections
    connections.close()


def test_entries_are_written_with_incident_source_and_time(
    connections: Pool, postgres_settings: WorkflowSettings
) -> None:
    audit = PostgresAuditLog(connections, "inc-1", "replay", postgres_settings.workflow_schema)
    audit.record(
        AuditEntry(
            actor="agent:investigation",
            action="tool_call",
            outcome="ok",
            tool="get_service_metrics",
            args={"service": "demo-api"},
            attempts=1,
            result={"p95": 2.1},
            flags=("role_change in lines.0.message",),
        )
    )
    audit.record(AuditEntry(actor="agent:investigation", action="tool_call", outcome="refused"))
    with connections.connection() as conn:
        rows = conn.execute("SELECT * FROM events ORDER BY id").fetchall()
    assert [(r["incident_id"], r["source"], r["outcome"]) for r in rows] == [
        ("inc-1", "replay", "ok"),
        ("inc-1", "replay", "refused"),
    ]
    assert rows[0]["args"] == {"service": "demo-api"} and rows[0]["result"] == {"p95": 2.1}
    assert rows[0]["flags"] == ["role_change in lines.0.message"] and rows[1]["flags"] == []
    assert rows[0]["at"] <= rows[1]["at"]


def test_written_rows_cannot_be_changed(connections: Pool) -> None:
    with connections.connection() as conn:
        conn.execute(
            "INSERT INTO events (source, actor, action, outcome) VALUES ('live', 'a', 'b', 'ok')"
        )
        with pytest.raises(errors.RaiseException, match="append-only"):
            conn.execute("UPDATE events SET outcome = 'error'")
        with pytest.raises(errors.RaiseException, match="append-only"):
            conn.execute("DELETE FROM events")

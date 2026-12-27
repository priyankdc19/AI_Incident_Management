"""The append-only audit log: who did what, with which arguments, what came back, and when.

The table lives in the `audit` schema, created by the database setup step and owned by the admin
(`incident_catalog.audit`); IncidentPilot's role may only add and read rows.
"""

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from psycopg import Connection, sql
from psycopg.rows import DictRow
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from incidentpilot.agents.tools import Mode

Outcome = Literal[
    "requested",
    "ok",
    "error",
    "refused",
    "unavailable",
    "approved",
    "rejected",
    "revision_requested",
    "expired",
    "paused",
    "resumed",
    "allowed_more",
    "handed_over",
]


@dataclass(frozen=True)
class AuditEntry:
    actor: str
    action: str
    outcome: Outcome
    tool: str | None = None
    args: dict[str, Any] = field(default_factory=dict)
    attempts: int = 0
    result: dict[str, Any] = field(default_factory=dict)
    flags: tuple[str, ...] = ()


class AuditLog(Protocol):
    def record(self, entry: AuditEntry) -> None: ...


class PostgresAuditLog:
    """One incident's audit trail. A failed write raises, so nothing runs unrecorded."""

    def __init__(
        self,
        connections: ConnectionPool[Connection[DictRow]],
        incident_id: str | None,
        source: Mode,
        schema: str = "audit",
    ) -> None:
        self.connections, self.incident_id, self.source = connections, incident_id, source
        self.insert = sql.SQL(
            "INSERT INTO {}.events (incident_id, source, actor, action, tool, args, outcome, "
            "attempts, result, flags) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
        ).format(sql.Identifier(schema))

    def record(self, entry: AuditEntry) -> None:
        with self.connections.connection() as conn:
            conn.execute(
                self.insert,
                (
                    self.incident_id,
                    self.source,
                    entry.actor,
                    entry.action,
                    entry.tool,
                    Jsonb(entry.args),
                    entry.outcome,
                    entry.attempts,
                    Jsonb(entry.result),
                    list(entry.flags),
                ),
            )


class MemoryAuditLog:
    """Keeps entries in a list: for tests and dry runs that have no database."""

    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    def record(self, entry: AuditEntry) -> None:
        self.entries.append(entry)

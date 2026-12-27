"""The incident index in Postgres. One firing episode (fingerprint and start time) is one incident,
so Alertmanager's repeat notifications do not open new ones.
"""

import uuid
from datetime import datetime
from typing import Any, Literal

from psycopg import Connection
from pydantic import BaseModel

from incidentpilot.workflow.state import Alert

Status = Literal["queued", "running", "awaiting_approval", "done", "failed"]
DDL = """
CREATE TABLE IF NOT EXISTS incidents (
    incident_id text PRIMARY KEY,
    fingerprint text NOT NULL,
    starts_at text NOT NULL,
    alert text NOT NULL,
    service text NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now(),
    status text NOT NULL DEFAULT 'queued',
    outcome text,
    error text,
    UNIQUE (fingerprint, starts_at)
)
"""


class IncidentRow(BaseModel):
    incident_id: str
    alert: str
    service: str
    received_at: datetime
    status: Status
    outcome: str | None
    error: str | None


def setup(conn: Connection[Any]) -> None:
    conn.execute(DDL)


def create(conn: Connection[Any], alert: Alert) -> str | None:
    """A new incident id, or None if this firing episode already has an incident."""
    row = conn.execute(
        "INSERT INTO incidents (incident_id, fingerprint, starts_at, alert, service) "
        "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (fingerprint, starts_at) DO NOTHING "
        "RETURNING incident_id",
        (
            f"inc-{uuid.uuid4().hex[:12]}",
            alert.fingerprint,
            alert.starts_at,
            alert.name,
            alert.service,
        ),
    ).fetchone()
    return None if row is None else str(row["incident_id"])


def set_status(
    conn: Connection[Any],
    incident_id: str,
    status: Status,
    outcome: str | None = None,
    error: str | None = None,
) -> None:
    conn.execute(
        "UPDATE incidents SET status = %s, outcome = %s, error = %s WHERE incident_id = %s",
        (status, outcome, error, incident_id),
    )


def take_for_resume(conn: Connection[Any], incident_id: str) -> bool:
    """Move a waiting incident back to `queued`, once: a second decision finds it taken."""
    row = conn.execute(
        "UPDATE incidents SET status = 'queued' "
        "WHERE incident_id = %s AND status = 'awaiting_approval' RETURNING incident_id",
        (incident_id,),
    ).fetchone()
    return row is not None


def recent(conn: Connection[Any], limit: int = 100) -> list[IncidentRow]:
    rows = conn.execute(
        "SELECT incident_id, alert, service, received_at, status, outcome, error "
        "FROM incidents ORDER BY received_at DESC LIMIT %s",
        (limit,),
    ).fetchall()
    return [IncidentRow(**r) for r in rows]


def get(conn: Connection[Any], incident_id: str) -> IncidentRow | None:
    row = conn.execute(
        "SELECT incident_id, alert, service, received_at, status, outcome, error "
        "FROM incidents WHERE incident_id = %s",
        (incident_id,),
    ).fetchone()
    return None if row is None else IncidentRow(**row)

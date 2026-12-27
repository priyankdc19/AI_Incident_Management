"""The incident index in Postgres. One firing episode (fingerprint and start time) is one incident,
so Alertmanager's repeat notifications do not open new ones.
"""

import uuid
from datetime import datetime
from typing import Any, Literal

from psycopg import Connection
from pydantic import BaseModel

from incidentpilot.harness.pause import PauseKind, resume_at
from incidentpilot.workflow.state import Alert

Status = Literal["queued", "running", "awaiting_approval", "paused", "done", "failed"]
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
);
-- pauses (decision 51): why, of which kind, when it may resume by itself (NULL: a person
-- decides), and how many automatic pauses came in a row, for the back-off
ALTER TABLE incidents ADD COLUMN IF NOT EXISTS pause_kind text;
ALTER TABLE incidents ADD COLUMN IF NOT EXISTS pause_reason text;
ALTER TABLE incidents ADD COLUMN IF NOT EXISTS resume_at timestamptz;
ALTER TABLE incidents ADD COLUMN IF NOT EXISTS pauses integer NOT NULL DEFAULT 0
"""


class IncidentRow(BaseModel):
    incident_id: str
    alert: str
    service: str
    received_at: datetime
    status: Status
    outcome: str | None
    error: str | None
    pause_kind: PauseKind | None = None
    pause_reason: str | None = None
    resume_at: datetime | None = None
    pauses: int = 0


def setup(conn: Connection[Any]) -> None:
    for statement in DDL.split(";"):
        conn.execute(statement)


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
    # leaving a pause clears it; an ending also resets the back-off count
    ended = status in ("done", "failed", "awaiting_approval")
    conn.execute(
        "UPDATE incidents SET status = %s, outcome = %s, error = %s, pause_kind = NULL, "
        "pause_reason = NULL, resume_at = NULL, pauses = CASE WHEN %s THEN 0 ELSE pauses END "
        "WHERE incident_id = %s",
        (status, outcome, error, ended, incident_id),
    )


def pause(
    conn: Connection[Any], incident_id: str, kind: PauseKind, reason: str, now: datetime
) -> datetime | None:
    """Mark the incident paused; returns when it may resume by itself (None: a person decides)."""
    row = conn.execute("SELECT pauses FROM incidents WHERE incident_id = %s", (incident_id,))
    found = row.fetchone()
    before = int(found["pauses"]) if found else 0
    at = resume_at(kind, before, now)
    automatic = at is not None
    conn.execute(
        "UPDATE incidents SET status = 'paused', pause_kind = %s, pause_reason = %s, "
        "resume_at = %s, pauses = pauses + %s WHERE incident_id = %s",
        (kind, reason, at, int(automatic), incident_id),
    )
    return at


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
        "SELECT incident_id, alert, service, received_at, status, outcome, error, "
        "pause_kind, pause_reason, resume_at, pauses "
        "FROM incidents ORDER BY received_at DESC LIMIT %s",
        (limit,),
    ).fetchall()
    return [IncidentRow(**r) for r in rows]


def get(conn: Connection[Any], incident_id: str) -> IncidentRow | None:
    row = conn.execute(
        "SELECT incident_id, alert, service, received_at, status, outcome, error, "
        "pause_kind, pause_reason, resume_at, pauses "
        "FROM incidents WHERE incident_id = %s",
        (incident_id,),
    ).fetchone()
    return None if row is None else IncidentRow(**row)

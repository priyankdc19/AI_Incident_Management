"""Continuing incidents after a stop (decision 51).

On start, incidents that were queued or running when the API stopped become `crash` pauses: due at
once if they are recent, waiting for a person if they are older than `max_age` (the alert is likely
over, and a person should decide whether to spend more on it). A background loop then continues
every paused incident whose resume time has come. Every pause is audited; the runner audits each
resume.
"""

import logging
import threading
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from psycopg import Connection
from psycopg.rows import DictRow
from psycopg_pool import ConnectionPool

from incidentpilot.api import incidents
from incidentpilot.harness.audit import AuditEntry, AuditLog

logger = logging.getLogger(__name__)

Continue = Callable[[str], None]


def recover(
    connections: ConnectionPool[Connection[DictRow]],
    audit_for: Callable[[str], AuditLog],
    now: datetime,
    max_age: timedelta,
) -> list[str]:
    """Pause every incident left queued or running by the last stop; returns their ids."""
    paused = []
    with connections.connection() as conn:
        for row in incidents.unfinished(conn):
            recent = now - row.received_at <= max_age
            reason = f"the API stopped while the incident was {row.status}"
            if not recent:
                reason += (
                    f"; it is over {max_age.total_seconds() / 3600:.0f} h old, a person decides"
                )
            at = incidents.pause(conn, row.incident_id, "crash", reason, now, automatic=recent)
            result: dict[str, Any] = {"kind": "crash", "reason": reason}
            result["resume_at"] = at and at.isoformat()
            audit_for(row.incident_id).record(
                AuditEntry("harness", "pause", "paused", result=result)
            )
            paused.append(row.incident_id)
    if paused:
        logger.warning("paused %d incidents left unfinished by the last stop", len(paused))
    return paused


def resume_due(
    connections: ConnectionPool[Connection[DictRow]], go: Continue, now: datetime
) -> list[str]:
    """Hand every paused incident whose resume time has come to `go`; returns their ids."""
    with connections.connection() as conn:
        due = incidents.take_due(conn, now)
    for incident_id in due:
        go(incident_id)
    return due


def loop(
    connections: ConnectionPool[Connection[DictRow]],
    go: Continue,
    clock: Callable[[], datetime],
    every_s: float,
    stop: threading.Event,
) -> None:
    """Check for due incidents now and then every `every_s` seconds, until `stop` is set."""
    while True:
        try:
            resume_due(connections, go, clock())
        except Exception:
            logger.exception("could not check for paused incidents to resume")
        if stop.wait(every_s):
            return

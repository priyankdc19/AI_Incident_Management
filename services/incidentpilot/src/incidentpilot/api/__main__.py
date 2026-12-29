"""Start the API: `uv run python -m incidentpilot.api` (listens on 127.0.0.1:8000).

Incidents run one at a time in a background thread, so a burst of alerts cannot overload the
laptop or the model budget. On start, incidents the last stop left unfinished are paused, and a
second thread continues every pause whose resume time has come (decision 51).
"""

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Any

import uvicorn
from langgraph.types import Command

from incidentpilot import memory, tracing
from incidentpilot.api import incidents, recovery
from incidentpilot.api.app import create_app
from incidentpilot.api.runner import run_live
from incidentpilot.harness import approvals
from incidentpilot.harness.approvals import utc_now
from incidentpilot.harness.audit import AuditLog, PostgresAuditLog
from incidentpilot.workflow.checkpoint import pool, saver
from incidentpilot.workflow.settings import WorkflowSettings
from incidentpilot.workflow.state import IncidentState


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = WorkflowSettings()
    tracing.configure()
    connections = pool(settings)
    with connections.connection() as conn:
        incidents.setup(conn)
        memory.setup(conn)
        approvals.setup(conn)
    checkpointer = saver(connections)
    worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="incident")

    def start(state: IncidentState) -> None:
        worker.submit(run_live, state.incident_id, state, settings, connections, checkpointer)

    def proceed(
        incident_id: str, graph_input: Command[Any] | None, change: dict[str, Any] | None
    ) -> None:
        worker.submit(
            run_live, incident_id, graph_input, settings, connections, checkpointer, change
        )

    def audit_for(incident_id: str) -> AuditLog:
        return PostgresAuditLog(connections, incident_id, "live", settings.audit_schema)

    # incidents the last stop left unfinished pause; the loop continues them and every due pause
    max_age = timedelta(hours=settings.resume_max_age_hours)
    recovery.recover(connections, audit_for, utc_now(), max_age)
    stop = threading.Event()
    checker = threading.Thread(
        target=recovery.loop,
        args=(connections, lambda i: proceed(i, None, None), utc_now, settings.resume_poll_s, stop),
        name="resume-due",
        daemon=True,
    )
    checker.start()
    app = create_app(connections, checkpointer, start, proceed, audit_for)
    try:
        uvicorn.run(app, host=settings.api_host, port=settings.api_port, log_level="info")
    finally:
        stop.set()
        worker.shutdown(wait=False, cancel_futures=True)
        connections.close()
        tracing.disable()  # sends what is still buffered


if __name__ == "__main__":
    main()

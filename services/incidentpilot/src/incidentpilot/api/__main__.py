"""Start the API: `uv run python -m incidentpilot.api` (listens on 127.0.0.1:8000).

Incidents run one at a time in a background thread, so a burst of alerts cannot overload the
laptop or the model budget.
"""

import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import uvicorn
from langgraph.types import Command

from incidentpilot import memory
from incidentpilot.api import incidents
from incidentpilot.api.app import create_app
from incidentpilot.api.runner import run_live
from incidentpilot.harness import approvals
from incidentpilot.workflow.checkpoint import pool, saver
from incidentpilot.workflow.settings import WorkflowSettings
from incidentpilot.workflow.state import ApprovalDecision, IncidentState


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = WorkflowSettings()
    connections = pool(settings)
    with connections.connection() as conn:
        incidents.setup(conn)
        memory.setup(conn)
        approvals.setup(conn)
    checkpointer = saver(connections)
    worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="incident")

    def start(state: IncidentState) -> None:
        worker.submit(run_live, state.incident_id, state, settings, connections, checkpointer)

    def resume(incident_id: str, decision: ApprovalDecision) -> None:
        answer: Command[Any] = Command(resume=decision.model_dump())
        worker.submit(run_live, incident_id, answer, settings, connections, checkpointer)

    app = create_app(connections, checkpointer, start, resume)
    try:
        uvicorn.run(app, host=settings.api_host, port=settings.api_port, log_level="info")
    finally:
        worker.shutdown(wait=False, cancel_futures=True)
        connections.close()


if __name__ == "__main__":
    main()

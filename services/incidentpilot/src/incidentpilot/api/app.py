"""Routes are thin: parse, record, hand the incident to the runner, read state back.

Approvals: `GET /approvals/pending` lists what waits for a person; `POST /approvals/{id}` hands a
decision to the waiting incident. There is no login in this demo: `by` names the person.
"""

from collections.abc import Callable
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, status
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg import Connection
from psycopg.rows import DictRow
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field

from incidentpilot.api import incidents
from incidentpilot.api.incidents import IncidentRow
from incidentpilot.api.runner import config
from incidentpilot.harness.approvals import Approval, PostgresApprovals, utc_now
from incidentpilot.workflow.state import Alert, ApprovalDecision, IncidentState

Start = Callable[[IncidentState], None]
Resume = Callable[[str, ApprovalDecision], None]


class Webhook(BaseModel):
    """The parts of an Alertmanager webhook payload we use."""

    status: str
    alerts: list[dict[str, Any]]


class Accepted(BaseModel):
    created: list[str]
    ignored: int


class DecisionIn(BaseModel):
    decision: Literal["approve", "reject", "request_revision"]
    by: str = Field(min_length=1)
    comment: str = ""


class IncidentDetail(BaseModel):
    incident: IncidentRow
    state: dict[str, Any] | None


def create_app(
    connections: ConnectionPool[Connection[DictRow]],
    checkpointer: PostgresSaver,
    start: Start,
    resume: Resume,
) -> FastAPI:
    app = FastAPI(title="IncidentPilot AI")
    approvals = PostgresApprovals(connections)

    @app.post("/alerts", status_code=status.HTTP_202_ACCEPTED)
    def receive_alerts(webhook: Webhook) -> Accepted:
        created: list[str] = []
        ignored = 0
        for item in webhook.alerts:
            if item.get("status") != "firing":
                ignored += 1
                continue
            alert = Alert.from_alertmanager(item)
            with connections.connection() as conn:
                incident_id = incidents.create(conn, alert)
            if incident_id is None:
                ignored += 1
                continue
            created.append(incident_id)
            start(IncidentState(incident_id=incident_id, source="live", alert=alert))
        return Accepted(created=created, ignored=ignored)

    @app.get("/incidents")
    def list_incidents() -> list[IncidentRow]:
        with connections.connection() as conn:
            return incidents.recent(conn)

    @app.get("/incidents/{incident_id}")
    def get_incident(incident_id: str) -> IncidentDetail:
        with connections.connection() as conn:
            row = incidents.get(conn, incident_id)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown incident")
        saved = checkpointer.get_tuple(config(incident_id))
        state = None
        if saved is not None:
            values = IncidentState.model_validate(saved.checkpoint["channel_values"])
            state = values.model_dump(mode="json")
        return IncidentDetail(incident=row, state=state)

    @app.get("/approvals/pending")
    def pending_approvals() -> list[Approval]:
        return approvals.pending(utc_now())

    @app.post("/approvals/{approval_id}", status_code=status.HTTP_202_ACCEPTED)
    def decide_approval(approval_id: str, body: DecisionIn) -> Approval:
        """Hand a person's decision to the waiting incident. The workflow applies it: checks the
        expiry, records it, and runs, hands over or revises (decisions 57 and 58)."""
        record = approvals.get(approval_id)
        if record is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown approval")
        if record.status != "pending":
            raise HTTPException(status.HTTP_409_CONFLICT, f"approval is {record.status}")
        with connections.connection() as conn:
            taken = incidents.take_for_resume(conn, record.incident_id)
        if not taken:
            raise HTTPException(status.HTTP_409_CONFLICT, "the incident is not waiting for this")
        resume(record.incident_id, ApprovalDecision(approval_id=approval_id, **body.model_dump()))
        return record

    return app

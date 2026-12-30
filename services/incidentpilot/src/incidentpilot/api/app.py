"""Routes are thin: parse, record, hand the incident to the runner, read state back.

Approvals: `GET /approvals/pending` lists what waits for a person; `POST /approvals/{id}` hands a
decision to the waiting incident. Pauses (decision 51): `pause` asks a running incident to stop
before its next step, `resume` continues a paused one, and `continue` is a person's decision on one
stopped at its step limit or budget. Each is audited. There is no login in this demo: `by` names the
person.
"""

from collections.abc import Callable
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, status
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import Command
from psycopg import Connection
from psycopg.rows import DictRow
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field, ValidationError
from pydantic_core import to_jsonable_python

from incidentpilot import tracing
from incidentpilot.api import incidents
from incidentpilot.api.incidents import IncidentRow
from incidentpilot.api.runner import config
from incidentpilot.harness.approvals import Approval, PostgresApprovals, utc_now
from incidentpilot.harness.audit import AuditEntry, AuditLog, Outcome
from incidentpilot.workflow.state import Alert, ApprovalDecision, IncidentState

Start = Callable[[IncidentState], None]
# continue an incident: with a resume value for an approval, or none (and an optional change to its
# state) for a pause
Proceed = Callable[[str, Command[Any] | None, dict[str, Any] | None], None]
AuditFor = Callable[[str], AuditLog]
# pauses that `resume` ends; the step limit and the budget need `continue`, a person's decision
RESUMABLE = ("manual", "crash", "model", "model_budget", "tool_server")
DECIDED = ("budget", "step_limit")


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


class PauseIn(BaseModel):
    by: str = Field(min_length=1)
    reason: str = ""


class ResumeIn(BaseModel):
    by: str = Field(min_length=1)


class ContinueIn(BaseModel):
    decision: Literal["allow_more", "hand_over"]
    by: str = Field(min_length=1)
    comment: str = ""


class IncidentDetail(BaseModel):
    incident: IncidentRow
    state: dict[str, Any] | None
    # a link to the incident's Langfuse trace, when tracing is on
    trace_url: str | None = None
    # set when the saved state was written by an older version and is not shown
    state_note: str | None = None


OLDER_STATE = (
    "saved by an older version of IncidentPilot; its state no longer matches and is not shown"
)


def read_state(values: dict[str, Any]) -> dict[str, Any] | None:
    """The saved state checked against today's schema, or None if an older version wrote it.

    The values go through plain JSON first: the checkpoint gives back model objects, which
    pydantic would accept unchecked, so a field added since (such as `root_cause_code`) would
    simply be missing."""
    try:
        return IncidentState.model_validate(to_jsonable_python(values)).model_dump(mode="json")
    except ValidationError:
        return None


def create_app(
    connections: ConnectionPool[Connection[DictRow]],
    checkpointer: PostgresSaver,
    start: Start,
    proceed: Proceed,
    audit_for: AuditFor,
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
        state = read_state(saved.checkpoint["channel_values"]) if saved is not None else None
        note = OLDER_STATE if saved is not None and state is None else None
        url = tracing.trace_url(row.trace_id) if row.trace_id else None
        return IncidentDetail(incident=row, state=state, trace_url=url, state_note=note)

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
        decision = ApprovalDecision(approval_id=approval_id, **body.model_dump())
        proceed(record.incident_id, Command(resume=decision.model_dump()), None)
        return record

    def _row(incident_id: str) -> IncidentRow:
        with connections.connection() as conn:
            row = incidents.get(conn, incident_id)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown incident")
        return row

    @app.post("/incidents/{incident_id}/pause", status_code=status.HTTP_202_ACCEPTED)
    def pause_incident(incident_id: str, body: PauseIn) -> IncidentRow:
        """Ask a queued or running incident to pause before its next step."""
        row = _row(incident_id)
        reason = f"{body.by} paused the incident" + (f": {body.reason}" if body.reason else "")
        with connections.connection() as conn:
            asked = incidents.request_pause(conn, incident_id, reason)
        if not asked:
            raise HTTPException(status.HTTP_409_CONFLICT, f"the incident is {row.status}")
        audit_for(incident_id).record(
            AuditEntry(f"person:{body.by}", "pause", "requested", result={"reason": reason})
        )
        return _row(incident_id)

    @app.post("/incidents/{incident_id}/resume", status_code=status.HTTP_202_ACCEPTED)
    def resume_incident(incident_id: str, body: ResumeIn) -> IncidentRow:
        """Resume a paused incident now. One stopped at its step limit or budget needs
        `continue` instead: a person decides whether more is worth it."""
        row = _row(incident_id)
        with connections.connection() as conn:
            taken = incidents.take_paused(conn, incident_id, RESUMABLE)
        if not taken:
            detail = f"the incident is {row.status}" + (
                f" ({row.pause_kind}): use continue" if row.pause_kind in DECIDED else ""
            )
            raise HTTPException(status.HTTP_409_CONFLICT, detail)
        audit_for(incident_id).record(AuditEntry(f"person:{body.by}", "resume", "resumed"))
        proceed(incident_id, None, None)
        return _row(incident_id)

    @app.post("/incidents/{incident_id}/continue", status_code=status.HTTP_202_ACCEPTED)
    def continue_incident(incident_id: str, body: ContinueIn) -> IncidentRow:
        """A person's decision on an incident stopped at its step limit or budget: allow one more
        full step and cost budget, or hand it over."""
        row = _row(incident_id)
        saved = checkpointer.get_tuple(config(incident_id))
        with connections.connection() as conn:
            taken = saved is not None and incidents.take_paused(conn, incident_id, DECIDED)
        if saved is None or not taken:
            raise HTTPException(status.HTTP_409_CONFLICT, f"the incident is {row.status}")
        state = IncidentState.model_validate(saved.checkpoint["channel_values"])
        if body.decision == "allow_more":
            change: dict[str, Any] = {"allowances": state.allowances + 1}
        else:
            reason = f"{body.by} handed the incident over" + (
                f": {body.comment}" if body.comment else ""
            )
            change = {"escalation_reason": reason}
        outcome: Outcome = "allowed_more" if body.decision == "allow_more" else "handed_over"
        audit_for(incident_id).record(
            AuditEntry(f"person:{body.by}", "continue", outcome, result={"comment": body.comment})
        )
        proceed(incident_id, None, change)
        return _row(incident_id)

    return app

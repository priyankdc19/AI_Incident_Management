"""Routes are thin: parse, record, hand the incident to the runner, read state back."""

from collections.abc import Callable
from typing import Any

from fastapi import FastAPI, HTTPException, status
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg import Connection
from psycopg.rows import DictRow
from psycopg_pool import ConnectionPool
from pydantic import BaseModel

from incidentpilot.api import incidents
from incidentpilot.api.incidents import IncidentRow
from incidentpilot.api.runner import config
from incidentpilot.workflow.state import Alert, IncidentState

Start = Callable[[IncidentState], None]


class Webhook(BaseModel):
    """The parts of an Alertmanager webhook payload we use."""

    status: str
    alerts: list[dict[str, Any]]


class Accepted(BaseModel):
    created: list[str]
    ignored: int


class IncidentDetail(BaseModel):
    incident: IncidentRow
    state: dict[str, Any] | None


def create_app(
    connections: ConnectionPool[Connection[DictRow]], checkpointer: PostgresSaver, start: Start
) -> FastAPI:
    app = FastAPI(title="IncidentPilot AI")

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

    return app

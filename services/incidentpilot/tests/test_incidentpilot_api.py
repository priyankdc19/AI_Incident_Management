"""The API and long-term memory on a throwaway Postgres schema, with a fake runner and a fake
Qdrant."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg import Connection
from psycopg.rows import DictRow
from psycopg_pool import ConnectionPool

from incidentpilot import memory
from incidentpilot.api import incidents
from incidentpilot.api.app import create_app
from incidentpilot.api.runner import config
from incidentpilot.harness import approvals as approval_records
from incidentpilot.harness.approvals import PostgresApprovals, new_approval, utc_now
from incidentpilot.knowledge.store import QdrantStore, StoredPoint
from incidentpilot.memory import LongTermMemory, skip_reason
from incidentpilot.workflow.checkpoint import pool, saver
from incidentpilot.workflow.graph import Agents, build_graph
from incidentpilot.workflow.settings import WorkflowSettings
from incidentpilot.workflow.state import (
    Alert,
    ApprovalDecision,
    Diagnosis,
    Fact,
    IncidentState,
    RemediationProposal,
    RuledOut,
    Triage,
    Verification,
)

FIRING = {
    "status": "firing",
    "labels": {"alertname": "ApiHighLatency", "service": "demo-api", "signal": "latency"},
    "annotations": {"summary": "The 95th percentile of demo API request time is above 1 second."},
    "startsAt": "2026-12-24T10:00:00Z",
    "fingerprint": "abc123",
}


def _webhook(*alerts: dict[str, Any]) -> dict[str, Any]:
    return {"status": "firing", "alerts": list(alerts), "version": "4"}


Pool = ConnectionPool[Connection[DictRow]]


@pytest.fixture
def connections(postgres_settings: WorkflowSettings) -> Iterator[Pool]:
    connections = pool(postgres_settings)
    with connections.connection() as conn:
        incidents.setup(conn)
        memory.setup(conn)
        approval_records.setup(conn)
    yield connections
    connections.close()


@pytest.fixture
def checkpointer(connections: Pool) -> PostgresSaver:
    return saver(connections)


class Started:
    def __init__(self) -> None:
        self.states: list[IncidentState] = []

    def __call__(self, state: IncidentState) -> None:
        self.states.append(state)


@pytest.fixture
def started() -> Started:
    return Started()


class Resumed:
    def __init__(self) -> None:
        self.decisions: list[tuple[str, ApprovalDecision]] = []

    def __call__(self, incident_id: str, decision: ApprovalDecision) -> None:
        self.decisions.append((incident_id, decision))


@pytest.fixture
def resumed() -> Resumed:
    return Resumed()


@pytest.fixture
def client(
    connections: Pool, checkpointer: PostgresSaver, started: Started, resumed: Resumed
) -> TestClient:
    return TestClient(create_app(connections, checkpointer, started, resumed))


def test_a_firing_alert_opens_a_live_incident(client: TestClient, started: Started) -> None:
    response = client.post("/alerts", json=_webhook(FIRING))
    assert response.status_code == 202
    created = response.json()["created"]
    assert len(created) == 1
    assert started.states[0].incident_id == created[0]
    assert started.states[0].source == "live"
    assert started.states[0].alert.name == "ApiHighLatency"


def test_repeat_and_resolved_notifications_open_nothing(
    client: TestClient, started: Started
) -> None:
    client.post("/alerts", json=_webhook(FIRING))
    again = client.post("/alerts", json=_webhook(FIRING)).json()
    resolved = client.post("/alerts", json=_webhook({**FIRING, "status": "resolved"})).json()
    new_episode = {**FIRING, "startsAt": "2026-12-24T11:00:00Z"}
    later = client.post("/alerts", json=_webhook(new_episode)).json()
    assert again == {"created": [], "ignored": 1}
    assert resolved == {"created": [], "ignored": 1}
    assert len(later["created"]) == 1
    assert len(started.states) == 2


def test_incident_views_show_the_index_and_the_saved_state(
    client: TestClient, checkpointer: PostgresSaver, started: Started
) -> None:
    incident_id = client.post("/alerts", json=_webhook(FIRING)).json()["created"][0]
    queued = client.get(f"/incidents/{incident_id}").json()
    assert queued["incident"]["status"] == "queued"
    assert queued["state"] is None

    def triage(state: IncidentState) -> dict[str, Any]:
        return {"escalation_reason": "test stops here"}

    def report(state: IncidentState) -> dict[str, Any]:
        return {"report": "done"}

    agents = Agents(triage, triage, triage, triage, triage, triage, triage, triage, report)
    graph = build_graph(agents, WorkflowSettings(_env_file=None), checkpointer)
    graph.invoke(started.states[0], config(incident_id))

    detail = client.get(f"/incidents/{incident_id}").json()
    assert detail["state"]["outcome"] == "escalated"
    assert [e["node"] for e in detail["state"]["timeline"]] == ["triage", "escalate", "report"]
    listed = client.get("/incidents").json()
    assert [i["incident_id"] for i in listed] == [incident_id]
    assert client.get("/incidents/inc-unknown").status_code == 404


def _resolved(**update: Any) -> IncidentState:
    state = IncidentState(
        incident_id="inc-mem",
        source="live",
        alert=Alert.from_alertmanager(FIRING),
        triage=Triage(severity="sev2", signal="latency", summary="slow"),
        diagnosis=Diagnosis(
            root_cause="one endpoint reads the whole table",
            confidence=0.9,
            confirmed_facts=[Fact(statement="p95 2 s on one endpoint", evidence_ids=["ev-1"])],
            ruled_out=[RuledOut(cause="provider", reason="healthy", evidence_ids=["ev-2"])],
            enough_evidence=True,
        ),
        proposal=RemediationProposal(
            action="recreate_index",
            params={"name": "ix_transactions_company"},
            risk="low",
            expected_effect="p95 recovers",
        ),
        approval_status="approved",
        verification=Verification(recovered=True, summary="p95 back to 0.05 s"),
        outcome="resolved",
    )
    return state.model_copy(update=update)


@pytest.mark.parametrize(
    ("update", "enabled", "reason"),
    [
        ({}, False, "writes are off"),
        ({"source": "replay"}, True, "only live"),
        ({"outcome": "escalated"}, True, "not resolved"),
        ({"approval_status": "not_requested"}, True, "not approved"),
        (
            {"verification": Verification(recovered=True, observed=False, summary="x")},
            True,
            "not observed",
        ),
    ],
)
def test_only_approved_verified_live_resolutions_are_remembered(
    update: dict[str, Any], enabled: bool, reason: str
) -> None:
    found = skip_reason(_resolved(**update), enabled)
    assert found is not None and reason in found
    assert skip_reason(_resolved(), True) is None


class FakeStore:
    def __init__(self) -> None:
        self.points: list[StoredPoint] = []

    def upsert(self, points: list[StoredPoint]) -> None:
        self.points += points


def test_a_resolution_is_stored_in_postgres_and_qdrant(connections: Pool) -> None:
    store = FakeStore()
    remember = LongTermMemory(
        connections, cast(QdrantStore, store), lambda text: [0.1] * 4, enabled=True
    )
    update = remember(_resolved())
    assert "stored as resolution-inc-mem" in update["timeline"][0].note
    payload = store.points[0].payload
    assert payload["source_type"] == "verified_resolution"
    assert payload["split"] == "live"
    assert "recreate_index" in payload["text"]
    with connections.connection() as conn:
        chunks = memory.stored_chunks(conn)
    assert [c.doc_id for c in chunks] == ["resolution-inc-mem"]


def test_an_evaluation_run_writes_nothing(connections: Pool) -> None:
    store = FakeStore()
    remember = LongTermMemory(
        connections, cast(QdrantStore, store), lambda text: [0.1] * 4, enabled=False
    )
    update = remember(_resolved())
    assert "not stored" in update["timeline"][0].note
    assert store.points == []
    with connections.connection() as conn:
        assert memory.stored_chunks(conn) == []


def test_the_graph_runs_remember_after_the_report() -> None:
    seen: list[str] = []

    def node(name: str) -> Any:
        def run(state: IncidentState) -> dict[str, Any]:
            seen.append(name)
            return {"escalation_reason": "stop"} if name == "triage" else {}

        return run

    agents = Agents(*(node(n) for n in ("triage", "i", "k", "d", "p", "a", "x", "v", "report")))
    graph = build_graph(agents, WorkflowSettings(_env_file=None), remember=node("remember"))
    graph.invoke(_resolved(outcome=None, approval_status=None))
    assert seen == ["triage", "report", "remember"]


# Approval endpoints (6.2c): the API hands a decision to the waiting incident; the workflow
# applies it.


def _waiting_for_approval(client: TestClient, connections: Pool, minutes: float = 15) -> str:
    incident_id = client.post("/alerts", json=_webhook(FIRING)).json()["created"][0]
    proposal = RemediationProposal(
        action="set_db_pool_size", params={"pool_size": 20}, risk="low", expected_effect="ok"
    )
    approval = new_approval(
        incident_id,
        proposal,
        utc_now(),
        timedelta(minutes=minutes),
        {"proposal": proposal.model_dump(), "root_cause": "pool too small"},
    )
    PostgresApprovals(connections).open(approval)
    with connections.connection() as conn:
        incidents.set_status(conn, incident_id, "awaiting_approval")
    return approval.approval_id


def test_pending_approvals_show_what_the_approver_needs(
    client: TestClient, connections: Pool
) -> None:
    approval_id = _waiting_for_approval(client, connections)
    [pending] = client.get("/approvals/pending").json()
    assert pending["approval_id"] == approval_id and pending["status"] == "pending"
    assert pending["request"]["root_cause"] == "pool too small"
    assert pending["params"] == {"pool_size": 20}


def test_an_expired_approval_is_not_listed(client: TestClient, connections: Pool) -> None:
    _waiting_for_approval(client, connections, minutes=-1)
    assert client.get("/approvals/pending").json() == []


def test_a_decision_resumes_the_incident_once(
    client: TestClient, connections: Pool, resumed: Resumed
) -> None:
    approval_id = _waiting_for_approval(client, connections)
    body = {"decision": "approve", "by": "alice", "comment": "go"}
    assert client.post(f"/approvals/{approval_id}", json=body).status_code == 202
    [(incident_id, decision)] = resumed.decisions
    assert decision == ApprovalDecision(approval_id=approval_id, **body)
    with connections.connection() as conn:
        row = incidents.get(conn, incident_id)
    assert row is not None and row.status == "queued"
    again = client.post(f"/approvals/{approval_id}", json=body)
    assert again.status_code == 409 and len(resumed.decisions) == 1


def test_a_decided_or_unknown_approval_cannot_be_decided(
    client: TestClient, connections: Pool, resumed: Resumed
) -> None:
    approval_id = _waiting_for_approval(client, connections)
    store = PostgresApprovals(connections)
    record = store.get(approval_id)
    assert record is not None
    store.save(record.model_copy(update={"status": "consumed"}))
    body = {"decision": "approve", "by": "alice"}
    refused = client.post(f"/approvals/{approval_id}", json=body)
    assert refused.status_code == 409 and refused.json()["detail"] == "approval is consumed"
    assert client.post("/approvals/apr-unknown", json=body).status_code == 404
    bad = client.post(f"/approvals/{approval_id}", json={"decision": "approve_all", "by": "a"})
    assert bad.status_code == 422
    assert resumed.decisions == []


# Pauses (6.4): recorded on the incident with a kind, a reason and when it may resume.


def test_a_pause_is_recorded_with_its_resume_time_and_back_off(
    client: TestClient, connections: Pool
) -> None:
    incident_id = client.post("/alerts", json=_webhook(FIRING)).json()["created"][0]
    now = datetime(2026, 12, 27, 9, 0, tzinfo=UTC)
    with connections.connection() as conn:
        first = incidents.pause(conn, incident_id, "tool_server", "server down", now)
        incidents.set_status(conn, incident_id, "running")
        second = incidents.pause(conn, incident_id, "tool_server", "still down", now)
        row = incidents.get(conn, incident_id)
    assert (first, second) == (now + timedelta(minutes=1), now + timedelta(minutes=5))
    assert row is not None and row.status == "paused" and row.pauses == 2
    assert (row.pause_kind, row.pause_reason, row.resume_at) == (
        "tool_server",
        "still down",
        second,
    )

    with connections.connection() as conn:
        waits = incidents.pause(conn, incident_id, "budget", "cost budget reached", now)
        row = incidents.get(conn, incident_id)
    assert waits is None and row is not None and row.resume_at is None and row.pauses == 2

    with connections.connection() as conn:
        incidents.set_status(conn, incident_id, "done", outcome="resolved")
        row = incidents.get(conn, incident_id)
    assert row is not None and row.pause_kind is None and row.pauses == 0


def test_setup_adds_the_pause_columns_to_an_existing_table(connections: Pool) -> None:
    with connections.connection() as conn:
        conn.execute("ALTER TABLE incidents DROP COLUMN pause_kind, DROP COLUMN pauses")
        incidents.setup(conn)
        names = {
            r["column_name"]
            for r in conn.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'incidents' AND table_schema = current_schema()"
            ).fetchall()
        }
    assert {"pause_kind", "pause_reason", "resume_at", "pauses"} <= names

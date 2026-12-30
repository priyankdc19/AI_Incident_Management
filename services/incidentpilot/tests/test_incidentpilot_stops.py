"""Each kind of stop, end to end (6.4c): the real runner, API routes, resume loop, incidents table,
checkpoints, approvals and audit log on Postgres, with scripted agents instead of the model and
the MCP servers.

Every test stops an incident, checks it does not continue before its rule allows, continues it the
way the API would, and counts the agent calls: no step that finished runs twice.
"""

from collections import Counter
from collections.abc import Callable, Iterator
from datetime import timedelta
from typing import Any

import httpx2
import openai
import pytest
from fastapi.testclient import TestClient
from incident_catalog import AUDIT_DDL
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import Command
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from psycopg import Connection

from incidentpilot import memory, tracing
from incidentpilot.agents.approval import ApprovalStep
from incidentpilot.api import incidents, recovery, runner
from incidentpilot.api.app import create_app
from incidentpilot.api.incidents import IncidentRow
from incidentpilot.harness import approvals as approval_records
from incidentpilot.harness.approvals import PostgresApprovals, utc_now
from incidentpilot.harness.audit import AuditLog, PostgresAuditLog
from incidentpilot.harness.policy import ToolUnavailableError
from incidentpilot.workflow.checkpoint import pool, saver
from incidentpilot.workflow.graph import Agents, PauseCheck, build_graph
from incidentpilot.workflow.settings import WorkflowSettings
from incidentpilot.workflow.state import (
    Diagnosis,
    Evidence,
    Fact,
    IncidentState,
    LLMCall,
    RemediationProposal,
    RuledOut,
    Triage,
    Verification,
)

Pool = runner.Pool
Fail = Callable[[], BaseException]


def _alert(fingerprint: str) -> dict[str, Any]:
    return {
        "status": "firing",
        "labels": {"alertname": "ApiHighLatency", "service": "demo-api", "signal": "latency"},
        "annotations": {"summary": "The 95th percentile of demo API request time is high."},
        "startsAt": "2026-12-28T10:00:00Z",
        "fingerprint": fingerprint,
    }


class Killed(BaseException):
    """Stands in for the API process dying mid-step: nothing catches it, nothing is saved."""


class Script:
    """Scripted agents that count their calls. `fail[node]` lists errors the node raises on its
    next calls, one per call; `during[node]` runs once inside the node (a person acting while the
    incident runs)."""

    def __init__(self, enough: bool = True, cost_usd: float = 0.0) -> None:
        self.calls: Counter[str] = Counter()
        self.fail: dict[str, list[Fail]] = {}
        self.during: dict[str, Callable[[], None]] = {}
        self.enough, self.cost_usd = enough, cost_usd

    def _enter(self, node: str) -> None:
        if self.fail.get(node):
            raise self.fail[node].pop(0)()
        if node in self.during:
            self.during.pop(node)()
        self.calls[node] += 1

    def agents(self, approval: ApprovalStep) -> Agents:
        def node(name: str, out: Callable[[IncidentState], dict[str, Any]]) -> Any:
            def run(state: IncidentState) -> dict[str, Any]:
                self._enter(name)
                return out(state)

            return run

        def proposal(state: IncidentState) -> dict[str, Any]:
            version = state.proposal.version + 1 if state.proposal else 1
            made = RemediationProposal(
                action="recreate_index",
                params={"name": "ix_transactions_company"},
                risk="low",
                expected_effect="latency recovers",
                version=version,
            )
            return {"proposal": made}

        def triage(state: IncidentState) -> dict[str, Any]:
            spent = LLMCall(agent="triage", prompt_version="v1", model="m", cost_usd=self.cost_usd)
            made = Triage(severity="sev2", signal="latency", summary="slow API")
            return {"triage": made, "llm_calls": [spent]}

        def investigate(state: IncidentState) -> dict[str, Any]:
            n = len(state.evidence) + 1
            return {"evidence": [Evidence(id=f"ev-{n}", tool="get_service_metrics", summary="up")]}

        diagnosis = Diagnosis(
            root_cause="one endpoint's queries scan the whole table",
            root_cause_code="missing_index",
            confidence=0.8,
            confirmed_facts=[Fact(statement="p95 rose on one endpoint", evidence_ids=["ev-1"])],
            ruled_out=[RuledOut(cause="pool too small", reason="not full", evidence_ids=["ev-1"])],
            enough_evidence=self.enough,
        )

        return Agents(
            triage=node("triage", triage),
            investigate=node("investigate", investigate),
            retrieve_knowledge=node("retrieve_knowledge", lambda state: {}),
            diagnose=node("diagnose", lambda state: {"diagnosis": diagnosis}),
            propose_remediation=node("propose_remediation", proposal),
            # not counted: a node that waits for a person runs again from its start when the
            # answer comes (LangGraph's interrupt), and reopens the same approval record
            approval=approval,
            execute=node("execute", lambda state: {}),
            verify=node(
                "verify",
                lambda state: {"verification": Verification(recovered=True, summary="checked")},
            ),
            report=node("report", lambda state: {"report": f"outcome {state.outcome}"}),
        )

    def build(self) -> runner.BuildGraph:
        def build(
            settings: WorkflowSettings,
            connections: Pool,
            checkpointer: PostgresSaver,
            audit: AuditLog,
            requested: PauseCheck,
        ) -> tuple[runner.Graph, Callable[[], None]]:
            approval = ApprovalStep(
                PostgresApprovals(connections), audit, utc_now, timedelta(minutes=15)
            )
            graph = build_graph(
                self.agents(approval), settings, checkpointer, pause_requested=requested
            )
            return graph, lambda: None

        return build


# the calls of an incident that reaches the approval: every step once
TO_APPROVAL = Counter(
    triage=1, investigate=1, retrieve_knowledge=1, diagnose=1, propose_remediation=1
)


class Stack:
    """The API and runner on a throwaway schema. `start` only records the new incident; the
    test runs it, as the API's single worker would."""

    def __init__(self, settings: WorkflowSettings, connections: Pool, script: Script) -> None:
        self.settings, self.connections, self.script = settings, connections, script
        self.checkpointer = saver(connections)
        self.started: list[IncidentState] = []
        app = create_app(
            connections, self.checkpointer, self.started.append, self.proceed, self.audit_for
        )
        self.client = TestClient(app)

    def audit_for(self, incident_id: str) -> AuditLog:
        return PostgresAuditLog(self.connections, incident_id, "live", self.settings.audit_schema)

    def proceed(
        self,
        incident_id: str,
        graph_input: IncidentState | Command[Any] | None,
        change: dict[str, Any] | None,
    ) -> None:
        runner.run_live(
            incident_id,
            graph_input,
            self.settings,
            self.connections,
            self.checkpointer,
            change,
            self.script.build(),
        )

    def open(self, fingerprint: str = "fp-1") -> str:
        body = {"status": "firing", "alerts": [_alert(fingerprint)]}
        incident_id: str = self.client.post("/alerts", json=body).json()["created"][0]
        return incident_id

    def start(self, incident_id: str) -> None:
        [state] = [s for s in self.started if s.incident_id == incident_id]
        self.proceed(incident_id, state, None)

    def row(self, incident_id: str) -> IncidentRow:
        with self.connections.connection() as conn:
            row = incidents.get(conn, incident_id)
        assert row is not None
        return row

    def state(self, incident_id: str) -> IncidentState:
        saved = self.checkpointer.get_tuple(runner.config(incident_id))
        assert saved is not None
        return IncidentState.model_validate(saved.checkpoint["channel_values"])

    def due(self, minutes: float) -> list[str]:
        """Run the resume loop's check once, `minutes` from now."""
        later = utc_now() + timedelta(minutes=minutes)
        return recovery.resume_due(self.connections, lambda i: self.proceed(i, None, None), later)

    def trail(self, incident_id: str) -> list[tuple[str, str, str]]:
        """The audit rows for pauses and what ended them, oldest first."""
        with self.connections.connection() as conn:
            rows = conn.execute(
                "SELECT actor, action, outcome FROM events WHERE incident_id = %s "
                "AND action IN ('pause', 'resume', 'continue') ORDER BY id",
                (incident_id,),
            ).fetchall()
        return [(r["actor"], r["action"], r["outcome"]) for r in rows]

    def approve(self, incident_id: str) -> None:
        [pending] = self.client.get("/approvals/pending").json()
        assert pending["incident_id"] == incident_id
        body = {"decision": "approve", "by": "alice"}
        response = self.client.post(f"/approvals/{pending['approval_id']}", json=body)
        assert response.status_code == 202


@pytest.fixture
def settings(postgres_settings: WorkflowSettings) -> WorkflowSettings:
    # the audit table lives in the throwaway schema too
    return postgres_settings.model_copy(update={"audit_schema": postgres_settings.workflow_schema})


@pytest.fixture
def connections(settings: WorkflowSettings) -> Iterator[Pool]:
    with Connection.connect(settings.conninfo(), autocommit=True) as conn:
        conn.execute(AUDIT_DDL)
    connections = pool(settings)
    with connections.connection() as conn:
        incidents.setup(conn)
        memory.setup(conn)
        approval_records.setup(conn)
    yield connections
    connections.close()


def _stack(settings: WorkflowSettings, connections: Pool, script: Script) -> Stack:
    return Stack(settings, connections, script)


def test_a_model_outage_pauses_backs_off_and_continues_at_the_failed_step(
    settings: WorkflowSettings, connections: Pool
) -> None:
    script = Script()
    request = httpx2.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
    script.fail["diagnose"] = [lambda: openai.APIConnectionError(request=request)] * 2
    stack = _stack(settings, connections, script)
    incident_id = stack.open()
    stack.start(incident_id)

    row = stack.row(incident_id)
    assert (row.status, row.pause_kind, row.pauses) == ("paused", "model", 1)
    assert stack.due(0) == [] and stack.due(0.5) == []  # backs off one minute first
    assert stack.due(1.1) == [incident_id]
    # still down: the second pause waits five minutes
    row = stack.row(incident_id)
    assert (row.status, row.pauses) == ("paused", 2)
    assert stack.due(4) == [] and stack.due(5.1) == [incident_id]

    assert stack.row(incident_id).status == "awaiting_approval"
    assert script.calls == TO_APPROVAL
    stack.approve(incident_id)
    row = stack.row(incident_id)
    assert (row.status, row.outcome) == ("done", "resolved")
    assert script.calls == TO_APPROVAL + Counter(execute=1, verify=1, report=1)
    assert stack.trail(incident_id) == [
        ("harness", "pause", "paused"),
        ("harness", "resume", "resumed"),
        ("harness", "pause", "paused"),
        ("harness", "resume", "resumed"),
    ]


def test_a_tool_server_outage_pauses_and_continues_once_the_server_is_back(
    settings: WorkflowSettings, connections: Pool
) -> None:
    script = Script()
    script.fail["investigate"] = [lambda: ToolUnavailableError("get_service_metrics", 3)]
    stack = _stack(settings, connections, script)
    incident_id = stack.open()
    stack.start(incident_id)

    row = stack.row(incident_id)
    assert (row.status, row.pause_kind) == ("paused", "tool_server")
    assert "unavailable after 3 attempts" in (row.pause_reason or "")
    saved = stack.state(incident_id)
    assert saved.triage is not None and saved.evidence == []
    assert stack.due(0.5) == [] and stack.due(1.1) == [incident_id]
    assert stack.row(incident_id).status == "awaiting_approval"
    assert script.calls == TO_APPROVAL
    assert len(stack.state(incident_id).evidence) == 1
    assert stack.trail(incident_id) == [
        ("harness", "pause", "paused"),
        ("harness", "resume", "resumed"),
    ]


def test_a_spent_budget_waits_for_a_person_who_allows_more(
    settings: WorkflowSettings, connections: Pool
) -> None:
    script = Script(cost_usd=0.06)  # triage alone spends more than the $0.05 budget
    stack = _stack(settings, connections, script)
    incident_id = stack.open()
    stack.start(incident_id)

    row = stack.row(incident_id)
    assert (row.status, row.pause_kind, row.resume_at) == ("paused", "budget", None)
    assert script.calls == Counter(triage=1)
    assert stack.due(60 * 24 * 30) == []  # never by itself
    resume = stack.client.post(f"/incidents/{incident_id}/resume", json={"by": "alice"})
    assert resume.status_code == 409  # a person decides, with continue
    body = {"decision": "allow_more", "by": "alice", "comment": "worth it"}
    assert stack.client.post(f"/incidents/{incident_id}/continue", json=body).status_code == 202

    assert stack.row(incident_id).status == "awaiting_approval"
    assert script.calls == TO_APPROVAL
    assert stack.state(incident_id).allowances == 1
    assert stack.trail(incident_id) == [
        ("harness", "pause", "paused"),
        ("person:alice", "continue", "allowed_more"),
        ("harness", "resume", "resumed"),
    ]


def test_the_step_limit_waits_for_a_person_who_hands_the_incident_over(
    settings: WorkflowSettings, connections: Pool
) -> None:
    script = Script(enough=False)  # never enough evidence: it loops until the limit
    limited = settings.model_copy(update={"max_investigation_loops": 6, "harness_max_steps": 15})
    stack = _stack(limited, connections, script)
    incident_id = stack.open()
    stack.start(incident_id)

    row = stack.row(incident_id)
    assert (row.status, row.pause_kind, row.resume_at) == ("paused", "step_limit", None)
    assert "step limit reached: 15 of 15" in (row.pause_reason or "")
    assert stack.due(60 * 24 * 30) == []
    calls = Counter(script.calls)
    body = {"decision": "hand_over", "by": "bob", "comment": "needs the provider"}
    assert stack.client.post(f"/incidents/{incident_id}/continue", json=body).status_code == 202

    row = stack.row(incident_id)
    assert (row.status, row.outcome) == ("done", "escalated")
    assert script.calls == calls + Counter(report=1)  # nothing else ran
    reason = stack.state(incident_id).escalation_reason
    assert reason == "bob handed the incident over: needs the provider"
    assert stack.trail(incident_id) == [
        ("harness", "pause", "paused"),
        ("person:bob", "continue", "handed_over"),
        ("harness", "resume", "resumed"),
    ]


def test_a_person_pauses_a_running_incident_and_resumes_it(
    settings: WorkflowSettings, connections: Pool
) -> None:
    script = Script()
    stack = _stack(settings, connections, script)
    incident_id = stack.open()

    def press_pause() -> None:
        body = {"by": "alice", "reason": "checking the database by hand"}
        response = stack.client.post(f"/incidents/{incident_id}/pause", json=body)
        assert response.status_code == 202

    script.during["investigate"] = press_pause
    stack.start(incident_id)

    row = stack.row(incident_id)
    assert (row.status, row.pause_kind, row.resume_at) == ("paused", "manual", None)
    assert script.calls == Counter(triage=1, investigate=1)  # the step under way finished
    assert stack.due(60 * 24 * 30) == []
    resume = stack.client.post(f"/incidents/{incident_id}/resume", json={"by": "alice"})
    assert resume.status_code == 202

    assert stack.row(incident_id).status == "awaiting_approval"
    assert script.calls == TO_APPROVAL
    assert stack.trail(incident_id) == [
        ("person:alice", "pause", "requested"),
        ("harness", "pause", "paused"),
        ("person:alice", "resume", "resumed"),
        ("harness", "resume", "resumed"),
    ]


def test_a_killed_api_continues_its_running_and_queued_incidents_on_start(
    settings: WorkflowSettings, connections: Pool
) -> None:
    script = Script()
    script.fail["diagnose"] = [Killed]
    stack = _stack(settings, connections, script)
    running, queued = stack.open("fp-running"), stack.open("fp-queued")
    with pytest.raises(Killed):
        stack.start(running)
    assert stack.row(running).status == "running" and stack.row(queued).status == "queued"
    assert script.calls == Counter(triage=1, investigate=1, retrieve_knowledge=1)

    # a new API process: what the last one left unfinished pauses, and is due at once
    now = utc_now()
    paused = recovery.recover(connections, stack.audit_for, now, timedelta(hours=24))
    assert sorted(paused) == sorted([running, queued])
    assert {stack.row(i).pause_kind for i in paused} == {"crash"}
    assert sorted(stack.due(0)) == sorted([running, queued])

    assert stack.row(running).status == stack.row(queued).status == "awaiting_approval"
    # the running incident continued at diagnose; the queued one started from its stored alert
    assert script.calls == TO_APPROVAL + TO_APPROVAL
    assert stack.state(running).triage is not None
    for incident_id in (running, queued):
        assert stack.trail(incident_id) == [
            ("harness", "pause", "paused"),
            ("harness", "resume", "resumed"),
        ]


def test_every_run_of_an_incident_is_traced_into_one_trace(
    settings: WorkflowSettings, connections: Pool, spans: InMemorySpanExporter
) -> None:
    script = Script()
    stack = _stack(settings, connections, script)
    incident_id = stack.open()

    def press_pause() -> None:
        # straight in the table: the test client's own thread would disturb the trace context,
        # which the real API (requests on other threads) does not
        with connections.connection() as conn:
            incidents.request_pause(conn, incident_id, "alice paused the incident")

    script.during["investigate"] = press_pause
    stack.start(incident_id)
    stack.client.post(f"/incidents/{incident_id}/resume", json={"by": "alice"})
    assert stack.row(incident_id).status == "awaiting_approval"

    trace = tracing.trace_id(incident_id)
    assert stack.row(incident_id).trace_id == trace
    url = stack.client.get(f"/incidents/{incident_id}").json()["trace_url"]
    assert url.endswith(f"/traces/{trace}")
    finished = list(spans.get_finished_spans())
    assert {format(s.context.trace_id, "032x") for s in finished} == {trace}
    # a root's parent only carries the chosen trace id: it is not one of the recorded spans
    ids = {s.context.span_id for s in finished}
    roots = [s for s in finished if s.parent is None or s.parent.span_id not in ids]
    assert [r.name for r in roots] == ["incident live", "incident live"]  # paused, resumed
    root_ids = {r.context.span_id for r in roots}
    steps = [s.name for s in finished if s.parent is not None and s.parent.span_id in root_ids]
    # run 1: triage, investigate, then the pause before retrieve_knowledge; run 2 starts there
    assert steps == [
        "triage",
        "investigate",
        "retrieve_knowledge",
        "retrieve_knowledge",
        "diagnose",
        "propose_remediation",
        "approval",
    ]
    status = {s.name: s.status.status_code.name for s in finished}
    assert "ERROR" not in status.values()  # a pause and a wait for approval are not errors

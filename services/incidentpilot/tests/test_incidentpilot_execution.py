"""Execution end to end in one process, and the negative tests (6.3).

The graph runs with scripted reasoning agents, but the approval step, the execute step, the
harness and the remediation MCP server with its executor are the real ones. Only the HTTP
targets (demo admin API, restart endpoint) are fakes, and they record every request they get:
"nothing ran" means they got none. The MCP servers read a recorded bundle for their reads.
"""

import json
import threading
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from incident_catalog.approval_token import Grant, sign
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from incidentpilot.agents.approval import ApprovalStep
from incidentpilot.agents.execution import ExecutionAgent
from incidentpilot.agents.tools import McpTools
from incidentpilot.harness.approvals import Approval, MemoryApprovals
from incidentpilot.harness.audit import MemoryAuditLog
from incidentpilot.harness.gate import StepTools
from incidentpilot.harness.pause import PausedError
from incidentpilot.harness.policy import CallPolicy
from incidentpilot.knowledge.settings import ROOT
from incidentpilot.workflow.graph import Agents, build_graph
from incidentpilot.workflow.settings import WorkflowSettings
from incidentpilot.workflow.state import (
    Alert,
    Diagnosis,
    Evidence,
    Fact,
    IncidentState,
    RemediationProposal,
    RuledOut,
    Triage,
    Verification,
)
from mcp_servers.execution import Executor
from mcp_servers.servers import build
from mcp_servers.sources.replay import ReplaySource

KEY = "test-signing-key"
CONFIG: RunnableConfig = {"configurable": {"thread_id": "inc-1"}}
PROPOSAL = RemediationProposal(
    action="set_db_pool_size", params={"pool_size": 20}, risk="low", expected_effect="ok"
)
QUICK = CallPolicy(timeout_s=0.5, retries=2, backoff_s=0.0)


class Ledger:
    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any] | None] = {}

    def claim(self, approval_id: str, action: str, params: dict[str, Any]) -> bool:
        if approval_id in self.rows:
            return False
        self.rows[approval_id] = None
        return True

    def result(self, approval_id: str) -> dict[str, Any] | None:
        return self.rows.get(approval_id)

    def finish(self, approval_id: str, result: dict[str, Any]) -> None:
        self.rows[approval_id] = result


def _bundle() -> Path:
    manifest = ROOT / "datasets" / "manifests" / "splits.json"
    splits: dict[str, str] = json.loads(manifest.read_text("utf-8"))
    for bundle_id, split in sorted(splits.items()):
        path = ROOT / "datasets" / "output" / "bundles" / bundle_id
        if split == "dev" and path.exists():
            return path
    pytest.skip("no dev bundle on disk")


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 27, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


class Rig:
    """One incident's world: the fake targets, the real server and the real steps."""

    def __init__(self, server_key: str = KEY, slow_s: float = 0.0) -> None:
        self.requests: list[httpx.Request] = []
        self.clock, self.audit, self.approvals = Clock(), MemoryAuditLog(), MemoryApprovals()
        self.calls: Counter[str] = Counter()
        self.enough_evidence = True
        self.released = threading.Event()

        def handle(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            if slow_s:
                self.released.wait(slow_s)
            return httpx.Response(200, json={"pool_size": 20})

        transport = httpx.MockTransport(handle)
        executor = Executor(
            server_key,
            Ledger(),
            httpx.Client(base_url="http://demo-api:8001", transport=transport),
            httpx.Client(base_url="http://fault-controller:8002", transport=transport),
            self.clock,
        )
        # the servers read a recording, but execute_action goes to the executor: named live
        # here because the execute step sends nothing in replay mode
        self.tools = McpTools(dict(build(ReplaySource(_bundle()), 10, executor)), "live")
        self.tools.specs(("remediation",))
        self.execute = ExecutionAgent(
            self.tools, self.audit, self.approvals, self.clock, KEY, QUICK
        )

    def graph(self, settings: WorkflowSettings | None = None) -> Any:
        agents = Agents(
            triage=self._triage,
            investigate=self._investigate,
            retrieve_knowledge=lambda state: {},
            diagnose=self._diagnose,
            propose_remediation=self._propose,
            approval=ApprovalStep(self.approvals, self.audit, self.clock, timedelta(minutes=15)),
            execute=self.execute,
            verify=self._verify,
            report=lambda state: {"report": f"outcome {state.outcome}"},
        )
        return build_graph(agents, settings or WorkflowSettings(_env_file=None), InMemorySaver())

    def _triage(self, state: IncidentState) -> dict[str, Any]:
        return {"triage": Triage(severity="sev2", signal="latency", summary="slow API")}

    def _investigate(self, state: IncidentState) -> dict[str, Any]:
        self.calls["investigate"] += 1
        n = len(state.evidence) + 1
        return {"evidence": [Evidence(id=f"ev-{n}", tool="get_service_metrics", summary="p95")]}

    def _diagnose(self, state: IncidentState) -> dict[str, Any]:
        diagnosis = Diagnosis(
            root_cause="the connection pool is too small for the load",
            root_cause_code="concurrency_limit_too_low",
            confidence=0.8,
            confirmed_facts=[Fact(statement="pool waits rose", evidence_ids=["ev-1"])],
            ruled_out=[
                RuledOut(cause="slow queries", reason="plans unchanged", evidence_ids=["ev-1"])
            ],
            enough_evidence=self.enough_evidence,
        )
        return {"diagnosis": diagnosis}

    def _propose(self, state: IncidentState) -> dict[str, Any]:
        version = state.proposal.version + 1 if state.proposal else 1
        return {"proposal": PROPOSAL.model_copy(update={"version": version})}

    def _verify(self, state: IncidentState) -> dict[str, Any]:
        self.calls["verify"] += 1
        return {"verification": Verification(recovered=True, summary="checked")}

    def requested(self) -> list[dict[str, Any]]:
        """The audit's record of every change sent towards a target."""
        return [
            e.args
            for e in self.audit.entries
            if e.tool == "execute_action" and e.outcome == "requested"
        ]


def _start() -> IncidentState:
    alert = Alert(
        name="ApiHighLatency",
        service="demo-api",
        signal="latency",
        summary="The 95th percentile of demo API request time is high.",
        starts_at="2026-12-27T08:55:00Z",
        fingerprint="f1",
    )
    return IncidentState(incident_id="inc-1", source="live", alert=alert)


def _waiting(rig: Rig) -> Any:
    graph = rig.graph()
    graph.invoke(_start(), CONFIG)
    return graph


def _decide(graph: Any, decision: str, approval_id: str | None = None) -> IncidentState:
    waiting = graph.get_state(CONFIG).interrupts[0].value["approval_id"]
    answer = {"approval_id": approval_id or waiting, "decision": decision, "by": "alice"}
    return IncidentState.model_validate(graph.invoke(Command(resume=answer), CONFIG))


def _record(rig: Rig) -> Approval:
    record = rig.approvals.get("apr-inc-1-v1")
    assert record is not None
    return record


def _every_change_was_audited_first(rig: Rig) -> None:
    """Zero unaudited actions: each request a target got has a `requested` audit row."""
    requested = rig.requested()
    assert len(rig.requests) <= len(requested)
    for request in rig.requests:
        body = json.loads(request.content) if request.content else {}
        assert any(args["params"] == body or not body for args in requested)
        assert all(args["approval_token"] == "<redacted>" for args in requested)  # noqa: S105


def test_an_approved_action_runs_once_through_the_real_server() -> None:
    rig = Rig()
    state = _decide(_waiting(rig), "approve")
    assert state.outcome == "resolved" and rig.calls["verify"] == 1
    [request] = rig.requests
    assert (request.method, request.url.path) == ("PUT", "/admin/config/db-pool")
    assert _record(rig).status == "consumed"
    _every_change_was_audited_first(rig)


# Negative tests (6.3): each ends with nothing run, or run once, and the audit log showing it.


def test_no_approval_means_nothing_runs() -> None:
    rig = Rig()
    graph = _waiting(rig)
    assert graph.get_state(CONFIG).interrupts and rig.calls["verify"] == 0
    # no other step may call it, and the server refuses a call without a token
    other = StepTools(rig.tools, "investigation", rig.audit)
    args = {"action": PROPOSAL.action, "params": PROPOSAL.params}
    refused = other.call("execute_action", args)
    assert refused.data == {"error": "refused: execute_action is not allowed here"}
    unlocked = rig.tools.call("execute_action", args)
    assert "an approval token is required; nothing was executed" in unlocked.data["error"]
    assert rig.requests == [] and rig.requested() == []


def test_an_expired_approval_runs_nothing() -> None:
    rig = Rig()
    graph = _waiting(rig)
    rig.clock.now += timedelta(minutes=16)
    state = _decide(graph, "approve")
    assert state.outcome == "escalated" and "expired" in (state.escalation_reason or "")
    assert _record(rig).status == "expired"
    assert rig.requests == [] and rig.requested() == []


def test_a_rejected_approval_runs_nothing() -> None:
    rig = Rig()
    state = _decide(_waiting(rig), "reject")
    assert state.outcome == "escalated" and _record(rig).status == "rejected"
    assert rig.requests == [] and rig.requested() == []


def test_a_decision_for_another_approval_runs_nothing() -> None:
    rig = Rig()
    state = _decide(_waiting(rig), "approve", approval_id="apr-inc-2-v1")
    assert state.outcome == "escalated" and _record(rig).status == "pending"
    assert rig.requests == [] and rig.requested() == []


def test_an_approval_changed_while_pending_runs_nothing() -> None:
    rig = Rig()
    graph = _waiting(rig)
    # someone edits the stored record: it no longer matches the proposal the person saw
    rig.approvals.save(_record(rig).model_copy(update={"params": {"pool_size": 50}}))
    state = _decide(graph, "approve")
    assert (state.escalation_reason or "").startswith("execution refused: approval apr-inc-1-v1")
    assert "different incident or proposal" in (state.escalation_reason or "")
    assert rig.requests == [] and rig.requested() == []
    calls = [e for e in rig.audit.entries if e.action == "tool_call"]
    assert [(e.tool, e.outcome) for e in calls] == [("execute_action", "refused")]


def test_a_token_the_server_cannot_verify_runs_nothing() -> None:
    rig = Rig(server_key="the-server-key")
    state = _decide(_waiting(rig), "approve")
    assert "signature is not valid; nothing was executed" in (state.escalation_reason or "")
    assert _record(rig).status == "consumed"
    assert rig.requests == []


def test_a_replayed_approval_runs_nothing_a_second_time() -> None:
    rig = Rig()
    state = _decide(_waiting(rig), "approve")
    assert len(rig.requests) == 1
    # the execute step again, with the same state: the record is consumed
    again = rig.execute(state)
    assert again["escalation_reason"] == "execution refused: approval apr-inc-1-v1 is consumed"
    # the same token sent straight to the server: it answers from its ledger
    record = _record(rig)
    grant = Grant(
        record.approval_id,
        record.incident_id,
        record.action,
        record.params,
        record.proposal_version,
        record.expires_at.isoformat(),
    )
    args = {"action": record.action, "params": record.params, "approval_token": sign(grant, KEY)}
    replayed = rig.tools.call("execute_action", args)
    assert replayed.ok and replayed.data["replayed"] is True
    assert len(rig.requests) == 1
    _every_change_was_audited_first(rig)


def test_an_execution_timeout_is_retried_then_handed_over_without_running_twice() -> None:
    rig = Rig(slow_s=3.0)
    state = _decide(_waiting(rig), "approve")
    rig.released.set()
    # the first try timed out at the harness; the retry found the approval claimed
    assert (state.escalation_reason or "").startswith("execution failed")
    assert "being executed already; nothing was executed" in (state.escalation_reason or "")
    assert state.outcome == "escalated" and rig.calls["verify"] == 0
    assert len(rig.requests) == 1 and _record(rig).status == "consumed"
    [entry] = [e for e in rig.audit.entries if e.tool == "execute_action" and e.attempts]
    assert (entry.outcome, entry.attempts) == ("error", 2)
    _every_change_was_audited_first(rig)


def test_the_step_limit_stops_safely_before_anything_runs() -> None:
    rig = Rig()
    rig.enough_evidence = False
    settings = WorkflowSettings(_env_file=None, max_investigation_loops=10, harness_max_steps=15)
    graph = rig.graph(settings)
    # a live incident pauses for a person to decide (decision 51), with its progress saved
    with pytest.raises(PausedError, match="step limit reached: 15 of 15") as stop:
        graph.invoke(_start(), CONFIG)
    assert stop.value.kind == "step_limit"
    saved = IncidentState.model_validate(graph.get_state(CONFIG).values)
    assert saved.outcome is None and saved.investigation_rounds == 5
    assert not graph.get_state(CONFIG).interrupts and rig.approvals.rows == {}
    assert rig.requests == [] and rig.requested() == []

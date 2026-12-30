"""The workflow graph with fake agents: every route, the loop bound, escalation and checkpoints."""

import json
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx2
import openai
import pytest
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from pydantic import BaseModel, ValidationError

from incidentpilot.agents.approval import ApprovalStep
from incidentpilot.harness import approvals as approval_records
from incidentpilot.harness.approvals import (
    Approval,
    Approvals,
    MemoryApprovals,
    PostgresApprovals,
)
from incidentpilot.harness.audit import MemoryAuditLog
from incidentpilot.harness.pause import PausedError
from incidentpilot.harness.policy import ToolUnavailableError
from incidentpilot.workflow.checkpoint import SERIALIZER, pool, postgres_checkpointer
from incidentpilot.workflow.graph import Agents, build_graph
from incidentpilot.workflow.settings import WorkflowSettings
from incidentpilot.workflow.state import (
    Alert,
    Diagnosis,
    Evidence,
    Fact,
    IncidentState,
    LLMCall,
    RemediationProposal,
    RuledOut,
    TimelineEvent,
    Triage,
    Verification,
)

WEBHOOK = {
    "status": "firing",
    "alerts": [
        {
            "status": "firing",
            "labels": {"alertname": "ApiHighLatency", "service": "demo-api", "signal": "latency"},
            "annotations": {"summary": "The 95th percentile of demo API request time is high."},
            "startsAt": "2026-12-21T22:55:34.064Z",
            "fingerprint": "97e73fdef41245f7",
        }
    ],
}


def _diagnosis(confidence: float = 0.8, enough: bool = True) -> Diagnosis:
    return Diagnosis(
        root_cause="one endpoint's queries scan the whole table",
        root_cause_code="missing_index",
        confidence=confidence,
        confirmed_facts=[Fact(statement="p95 rose on one endpoint", evidence_ids=["ev-1"])],
        ruled_out=[RuledOut(cause="pool too small", reason="pool not full", evidence_ids=["ev-1"])],
        enough_evidence=enough,
    )


def _proposal(action: str, params: dict[str, Any] | None = None) -> RemediationProposal:
    return RemediationProposal(
        action=action, params=params or {}, risk="low", expected_effect="latency recovers"
    )


class FakeClock:
    """A clock the test moves forward, instead of sleeping."""

    def __init__(self) -> None:
        self.now = datetime(2026, 12, 27, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


class FakeAgents:
    """Scripted agents that count their calls."""

    def __init__(
        self,
        diagnosis: Diagnosis | None = None,
        proposal: RemediationProposal | None = None,
        recovered: bool = True,
        triage_gives_up: bool = False,
        auto_approve: bool = True,
        approvals: Approvals | None = None,
    ) -> None:
        self.calls: Counter[str] = Counter()
        self.audit = MemoryAuditLog()
        self.approvals = approvals or MemoryApprovals()
        self.clock = FakeClock()
        self._auto_approve = auto_approve
        self._diagnosis = diagnosis or _diagnosis()
        self._proposal = proposal or _proposal(
            "recreate_index", {"name": "ix_transactions_company"}
        )
        self._recovered = recovered
        self._triage_gives_up = triage_gives_up

    def agents(self) -> Agents:
        return Agents(
            triage=self.triage,
            investigate=self.investigate,
            retrieve_knowledge=self.retrieve_knowledge,
            diagnose=self.diagnose,
            propose_remediation=self.propose_remediation,
            approval=ApprovalStep(
                self.approvals,
                self.audit,
                self.clock,
                timedelta(minutes=15),
                eval_auto_approve=self._auto_approve,
            ),
            execute=self.execute,
            verify=self.verify,
            report=self.report,
        )

    def triage(self, state: IncidentState) -> dict[str, Any]:
        self.calls["triage"] += 1
        if self._triage_gives_up:
            return {"escalation_reason": "triage output did not parse twice"}
        return {"triage": Triage(severity="sev2", signal="latency", summary="slow API")}

    def investigate(self, state: IncidentState) -> dict[str, Any]:
        self.calls["investigate"] += 1
        n = len(state.evidence) + 1
        return {"evidence": [Evidence(id=f"ev-{n}", tool="get_service_metrics", summary="p95 up")]}

    def retrieve_knowledge(self, state: IncidentState) -> dict[str, Any]:
        self.calls["retrieve_knowledge"] += 1
        return {}

    def diagnose(self, state: IncidentState) -> dict[str, Any]:
        self.calls["diagnose"] += 1
        return {"diagnosis": self._diagnosis}

    def propose_remediation(self, state: IncidentState) -> dict[str, Any]:
        self.calls["propose_remediation"] += 1
        # like the real agent: a new proposal gets the next version
        version = state.proposal.version + 1 if state.proposal else 1
        return {"proposal": self._proposal.model_copy(update={"version": version})}

    def execute(self, state: IncidentState) -> dict[str, Any]:
        self.calls["execute"] += 1
        return {}

    def verify(self, state: IncidentState) -> dict[str, Any]:
        self.calls["verify"] += 1
        return {"verification": Verification(recovered=self._recovered, summary="checked")}

    def report(self, state: IncidentState) -> dict[str, Any]:
        self.calls["report"] += 1
        return {"report": f"outcome {state.outcome}"}


def _start() -> IncidentState:
    return IncidentState(incident_id="inc-1", source="replay", alert=Alert.from_webhook(WEBHOOK))


def _run(fake: FakeAgents, settings: WorkflowSettings | None = None) -> IncidentState:
    graph = build_graph(fake.agents(), settings or WorkflowSettings(_env_file=None))
    return IncidentState.model_validate(graph.invoke(_start()))


def _nodes(state: IncidentState) -> list[str]:
    return [event.node for event in state.timeline]


def test_alert_is_read_from_a_recorded_webhook() -> None:
    bundles = Path(__file__).parents[3] / "datasets" / "output" / "bundles"
    recorded = next(bundles.glob("*/alert.json"), None) if bundles.exists() else None
    payload = json.loads(recorded.read_text()) if recorded else WEBHOOK
    alert = Alert.from_webhook(payload)
    assert alert.name.startswith(("Api", "Job", "Reconciliation"))
    assert alert.service and alert.signal and alert.fingerprint


def test_change_action_goes_through_approval_and_verify() -> None:
    fake = FakeAgents()
    state = _run(fake)
    assert _nodes(state) == [
        "triage",
        "investigate",
        "retrieve_knowledge",
        "diagnose",
        "propose_remediation",
        "approval",
        "execute",
        "verify",
        "report",
    ]
    assert state.approval_status == "approved" and state.approval_by == "eval:auto-approve"
    assert state.outcome == "resolved"
    assert state.report == "outcome resolved"


def test_insufficient_evidence_loops_back_at_most_twice() -> None:
    fake = FakeAgents(diagnosis=_diagnosis(enough=False))
    state = _run(fake)
    assert fake.calls["investigate"] == 3
    assert fake.calls["diagnose"] == 3
    assert [e.id for e in state.evidence] == ["ev-1", "ev-2", "ev-3"]
    assert state.outcome == "resolved"


def test_loop_bound_comes_from_settings() -> None:
    fake = FakeAgents(diagnosis=_diagnosis(enough=False))
    _run(fake, WorkflowSettings(_env_file=None, max_investigation_loops=0))
    assert fake.calls["investigate"] == 1


def test_low_confidence_escalates_instead_of_proposing() -> None:
    fake = FakeAgents(diagnosis=_diagnosis(confidence=0.3))
    state = _run(fake)
    assert fake.calls["propose_remediation"] == 0
    assert _nodes(state)[-2:] == ["escalate", "report"]
    assert state.outcome == "escalated"
    assert state.escalation_reason is not None
    assert "0.30" in state.escalation_reason
    assert state.proposal is not None and state.proposal.action == "escalate_to_human"
    assert "0.30" in state.proposal.rationale


def test_an_agent_that_gives_up_escalates_at_once() -> None:
    fake = FakeAgents(triage_gives_up=True)
    state = _run(fake)
    assert _nodes(state) == ["triage", "escalate", "report"]
    assert state.escalation_reason == "triage output did not parse twice"
    assert state.outcome == "escalated"
    assert state.proposal is None


def test_no_action_monitor_skips_approval() -> None:
    fake = FakeAgents(proposal=_proposal("no_action_monitor"))
    state = _run(fake)
    assert "approval" not in _nodes(state)
    assert fake.calls["verify"] == 1
    assert state.outcome == "closed_no_action"


def test_escalate_to_human_skips_approval_and_verify() -> None:
    fake = FakeAgents(proposal=_proposal("escalate_to_human"))
    state = _run(fake)
    assert fake.calls["verify"] == 0
    assert _nodes(state)[-2:] == ["escalate", "report"]
    assert state.outcome == "escalated"


def test_symptom_that_does_not_recover_escalates() -> None:
    state = _run(FakeAgents(recovered=False))
    assert state.outcome == "escalated"
    assert state.escalation_reason == "the symptom did not recover"


def test_diagnosis_without_ruled_out_fails_validation() -> None:
    with pytest.raises(ValidationError, match="ruled_out"):
        Diagnosis.model_validate(_diagnosis().model_dump() | {"ruled_out": []})


def test_fact_without_evidence_fails_validation() -> None:
    with pytest.raises(ValidationError):
        Fact(statement="p95 rose", evidence_ids=[])


def test_action_outside_the_catalog_fails_validation() -> None:
    with pytest.raises(ValidationError, match="not in the action catalog"):
        _proposal("drop_database")
    with pytest.raises(ValidationError):
        _proposal("recreate_index", {"name": "x", "extra": 1})


def test_checkpoint_round_trip_keeps_the_state_types() -> None:
    fake = FakeAgents()
    graph = build_graph(
        fake.agents(), WorkflowSettings(_env_file=None), InMemorySaver(serde=SERIALIZER)
    )
    config: RunnableConfig = {"configurable": {"thread_id": "inc-1"}}
    graph.invoke(_start(), config)
    saved = graph.get_state(config).values
    assert isinstance(saved["diagnosis"], Diagnosis)
    assert isinstance(saved["proposal"], RemediationProposal)
    assert saved["outcome"] == "resolved"


class Unlisted(BaseModel):
    value: int = 1


def test_checkpoint_serializer_refuses_classes_outside_the_state() -> None:
    restored = SERIALIZER.loads_typed(SERIALIZER.dumps_typed(Unlisted()))
    assert not isinstance(restored, Unlisted)


def test_run_resumes_from_the_postgres_checkpoint_after_a_crash(
    postgres_settings: WorkflowSettings,
) -> None:
    fake = FakeAgents()
    crashing = FakeAgents()

    def crash(state: IncidentState) -> dict[str, Any]:
        raise RuntimeError("process killed")

    config: RunnableConfig = {"configurable": {"thread_id": "inc-crash"}}
    with postgres_checkpointer(postgres_settings) as saver:
        agents = crashing.agents()
        broken = Agents(**{**agents.__dict__, "diagnose": crash})
        with pytest.raises(RuntimeError, match="process killed"):
            build_graph(broken, postgres_settings, saver).invoke(_start(), config)

    # A new process: a fresh graph and connection, resumed with no input.
    with postgres_checkpointer(postgres_settings) as saver:
        graph = build_graph(fake.agents(), postgres_settings, saver)
        state = IncidentState.model_validate(graph.invoke(None, config))
    assert crashing.calls["investigate"] == 1
    assert fake.calls["triage"] == fake.calls["investigate"] == 0
    assert fake.calls["diagnose"] == 1
    assert state.outcome == "resolved"
    assert _nodes(state)[:3] == ["triage", "investigate", "retrieve_knowledge"]


def test_a_node_that_writes_its_own_note_gets_one_timeline_entry() -> None:
    def remember(state: IncidentState) -> dict[str, Any]:
        return {"timeline": [TimelineEvent(node="remember", note="not stored")]}

    graph = build_graph(FakeAgents().agents(), WorkflowSettings(_env_file=None), remember=remember)
    state = IncidentState.model_validate(graph.invoke(_start()))
    assert [(e.node, e.note) for e in state.timeline if e.node == "remember"] == [
        ("remember", "not stored")
    ]


def test_the_step_limit_stops_a_runaway_loop_and_hands_over() -> None:
    fake = FakeAgents(diagnosis=_diagnosis(enough=False))
    settings = WorkflowSettings(_env_file=None, max_investigation_loops=10, harness_max_steps=15)
    state = IncidentState.model_validate(build_graph(fake.agents(), settings).invoke(_start()))
    assert state.outcome == "escalated"
    assert state.escalation_reason == "step limit reached: 15 of 15"
    assert fake.calls["investigate"] == 5 and fake.calls["diagnose"] == 4
    assert _nodes(state)[-3:] == ["diagnose", "escalate", "report"]
    assert state.timeline[-3].note == "stopped: step limit reached: 15 of 15"


def test_the_longest_normal_incident_fits_in_the_step_limit() -> None:
    fake = FakeAgents(diagnosis=_diagnosis(enough=False))
    state = IncidentState.model_validate(
        build_graph(fake.agents(), WorkflowSettings(_env_file=None)).invoke(_start())
    )
    assert fake.calls["investigate"] == 3 and fake.calls["verify"] == 1
    assert state.outcome == "resolved"


def test_a_spent_budget_stops_before_the_next_step() -> None:
    spent = LLMCall(agent="triage", prompt_version="v1", model="m", cost_usd=0.06)
    start = _start().model_copy(update={"llm_calls": [spent]})
    fake = FakeAgents()
    state = IncidentState.model_validate(
        build_graph(fake.agents(), WorkflowSettings(_env_file=None)).invoke(start)
    )
    assert fake.calls["triage"] == 0
    assert state.escalation_reason == "cost budget reached: $0.0600 of $0.05"
    assert state.outcome == "escalated" and state.report


def test_a_tool_that_stays_unavailable_hands_the_incident_over() -> None:
    fake = FakeAgents()

    def investigate(state: IncidentState) -> dict[str, Any]:
        raise ToolUnavailableError("get_service_metrics", 3)

    agents = fake.agents()
    agents = Agents(**{**agents.__dict__, "investigate": investigate})
    state = IncidentState.model_validate(
        build_graph(agents, WorkflowSettings(_env_file=None)).invoke(_start())
    )
    assert state.escalation_reason == "tool get_service_metrics unavailable after 3 attempts"
    assert fake.calls["diagnose"] == 0
    assert _nodes(state) == ["triage", "investigate", "escalate", "report"]


# Approval: the run stops at the approval step until a person decides (6.2).

CONFIG: RunnableConfig = {"configurable": {"thread_id": "inc-1"}}


def _waiting(fake: FakeAgents, start: IncidentState | None = None) -> tuple[Any, IncidentState]:
    graph = build_graph(fake.agents(), WorkflowSettings(_env_file=None), InMemorySaver())
    state = IncidentState.model_validate(graph.invoke(start or _start(), CONFIG))
    return graph, state


def _decide(
    graph: Any, decision: str, comment: str = "", approval: str | None = None
) -> IncidentState:
    approval = approval or graph.get_state(CONFIG).interrupts[0].value["approval_id"]
    answer = {"approval_id": approval, "decision": decision, "by": "alice", "comment": comment}
    return IncidentState.model_validate(graph.invoke(Command(resume=answer), CONFIG))


def test_a_change_proposal_stops_at_approval_and_runs_nothing() -> None:
    fake = FakeAgents(auto_approve=False)
    flagged = Evidence(id="ev-9", tool="search_logs", summary="x", flags=["role_change in m"])
    graph, state = _waiting(fake, _start().model_copy(update={"evidence": [flagged]}))
    assert state.outcome is None and state.approval_status is None
    assert fake.calls["execute"] == 0 and fake.calls["verify"] == 0
    [waiting] = graph.get_state(CONFIG).interrupts
    assert waiting.value["proposal"]["action"] == "recreate_index"
    assert waiting.value["flagged_evidence"] == {"ev-9": ["role_change in m"]}
    assert fake.audit.entries == []


def test_an_approval_resumes_into_execute_and_verify() -> None:
    fake = FakeAgents(auto_approve=False)
    graph, _ = _waiting(fake)
    state = _decide(graph, "approve")
    assert state.outcome == "resolved" and state.approval_by == "alice"
    assert fake.calls["execute"] == 1 and fake.calls["triage"] == 1
    [entry] = fake.audit.entries
    assert (entry.actor, entry.action, entry.outcome) == ("person:alice", "approval", "approved")
    assert entry.args == {"action": "recreate_index", "params": {"name": "ix_transactions_company"}}


def test_a_rejection_hands_the_incident_over_and_runs_nothing() -> None:
    fake = FakeAgents(auto_approve=False)
    graph, _ = _waiting(fake)
    state = _decide(graph, "reject", "too risky during market hours")
    assert state.outcome == "escalated"
    assert state.escalation_reason == "alice rejected the proposal: too risky during market hours"
    assert fake.calls["execute"] == 0
    assert _nodes(state)[-3:] == ["approval", "escalate", "report"]


def test_a_revision_request_goes_back_to_the_proposal_and_asks_again() -> None:
    fake = FakeAgents(auto_approve=False)
    graph, _ = _waiting(fake)
    state = _decide(graph, "request_revision", "use a smaller change")
    assert fake.calls["propose_remediation"] == 2 and state.outcome is None
    assert graph.get_state(CONFIG).interrupts
    state = _decide(graph, "approve")
    assert state.outcome == "resolved"
    assert [e.outcome for e in fake.audit.entries] == ["revision_requested", "approved"]


def test_a_live_incident_always_waits_even_with_auto_approve_on() -> None:
    fake = FakeAgents(auto_approve=True)
    graph, state = _waiting(fake, _start().model_copy(update={"source": "live"}))
    assert graph.get_state(CONFIG).interrupts and state.outcome is None
    assert fake.calls["execute"] == 0


def test_an_unknown_decision_is_refused() -> None:
    graph, _ = _waiting(FakeAgents(auto_approve=False))
    with pytest.raises(ValidationError):
        _decide(graph, "approve_everything")


def test_a_run_waiting_for_approval_resumes_after_a_restart(
    postgres_settings: WorkflowSettings,
) -> None:
    config: RunnableConfig = {"configurable": {"thread_id": "inc-wait"}}
    connections = pool(postgres_settings, size=2)
    with connections.connection() as conn:
        approval_records.setup(conn)
    with postgres_checkpointer(postgres_settings) as saver:
        first = FakeAgents(auto_approve=False, approvals=PostgresApprovals(connections))
        build_graph(first.agents(), postgres_settings, saver).invoke(_start(), config)

    # A new process: a fresh graph and connection, resumed with the decision only.
    stored = PostgresApprovals(connections)
    with postgres_checkpointer(postgres_settings) as saver:
        fake = FakeAgents(auto_approve=False, approvals=stored)
        graph = build_graph(fake.agents(), postgres_settings, saver)
        decision = {"approval_id": "apr-inc-1-v1", "decision": "approve", "by": "alice"}
        state = IncidentState.model_validate(graph.invoke(Command(resume=decision), config))
    approval = stored.get("apr-inc-1-v1")
    connections.close()
    assert state.outcome == "resolved"
    assert fake.calls["triage"] == 0 and fake.calls["propose_remediation"] == 0
    assert fake.calls["execute"] == 1
    assert approval is not None and approval.status == "approved"
    assert approval.decided_by == "alice" and approval.proposal_version == 1


def _stored(fake: FakeAgents) -> list[Approval]:
    assert isinstance(fake.approvals, MemoryApprovals)
    return list(fake.approvals.rows.values())


def test_a_decision_after_the_expiry_runs_nothing_and_hands_over() -> None:
    fake = FakeAgents(auto_approve=False)
    graph, _ = _waiting(fake)
    fake.clock.now += timedelta(minutes=15)
    state = _decide(graph, "approve")
    assert state.approval_status == "expired" and fake.calls["execute"] == 0
    assert state.outcome == "escalated"
    assert state.escalation_reason == "approval apr-inc-1-v1 expired before a decision"
    stored = fake.approvals.get("apr-inc-1-v1")
    assert stored is not None and stored.status == "expired"


def test_a_decision_for_another_approval_is_refused() -> None:
    fake = FakeAgents(auto_approve=False)
    graph, _ = _waiting(fake)
    state = _decide(graph, "approve", approval="apr-inc-other-v1")
    assert fake.calls["execute"] == 0 and state.outcome == "escalated"
    assert state.escalation_reason == "the decision was for apr-inc-other-v1, not apr-inc-1-v1"
    assert fake.audit.entries[-1].outcome == "refused"
    stored = fake.approvals.get("apr-inc-1-v1")
    assert stored is not None and stored.status == "pending"


def test_each_proposal_version_gets_its_own_approval() -> None:
    fake = FakeAgents(auto_approve=False)
    graph, _ = _waiting(fake)
    _decide(graph, "request_revision", "smaller change")
    assert graph.get_state(CONFIG).interrupts[0].value["approval_id"] == "apr-inc-1-v2"
    state = _decide(graph, "approve")
    assert state.outcome == "resolved" and state.approval_id == "apr-inc-1-v2"
    assert {a.approval_id: a.status for a in _stored(fake)} == {
        "apr-inc-1-v1": "revision_requested",
        "apr-inc-1-v2": "approved",
    }


def test_resuming_reopens_the_same_approval_record() -> None:
    fake = FakeAgents(auto_approve=False)
    graph, _ = _waiting(fake)
    fake.clock.now += timedelta(minutes=5)
    _decide(graph, "approve")
    [approval] = _stored(fake)
    assert approval.created_at == datetime(2026, 12, 27, 9, 0, tzinfo=UTC)
    assert approval.expires_at == approval.created_at + timedelta(minutes=15)


# Pausing (6.4): a live incident that cannot take its next step pauses with its progress saved;
# continuing runs the stopped step again. Replays hand over as before.


def _live() -> IncidentState:
    return _start().model_copy(update={"source": "live"})


def _with(fake: FakeAgents, **nodes: Any) -> Agents:
    return Agents(**{**fake.agents().__dict__, **nodes})


def test_a_tool_server_outage_pauses_a_live_incident_and_continues_at_that_step() -> None:
    fake = FakeAgents(auto_approve=False)
    down = [True]

    def investigate(state: IncidentState) -> dict[str, Any]:
        if down.pop() if down else False:
            raise ToolUnavailableError("get_service_metrics", 3)
        return fake.investigate(state)

    graph = build_graph(
        _with(fake, investigate=investigate), WorkflowSettings(_env_file=None), InMemorySaver()
    )
    with pytest.raises(PausedError, match="unavailable after 3 attempts") as stop:
        graph.invoke(_live(), CONFIG)
    assert stop.value.kind == "tool_server"
    saved = IncidentState.model_validate(graph.get_state(CONFIG).values)
    assert saved.triage is not None and saved.evidence == [] and saved.escalation_reason is None
    assert graph.get_state(CONFIG).next == ("investigate",)
    graph.invoke(None, CONFIG)
    assert fake.calls["triage"] == 1 and fake.calls["investigate"] == 1
    assert graph.get_state(CONFIG).interrupts  # on to the approval, as usual


def test_a_model_outage_pauses_a_live_incident_but_a_replay_raises() -> None:
    def diagnose(state: IncidentState) -> dict[str, Any]:
        raise openai.APIConnectionError(request=httpx2.Request("POST", "https://openrouter.ai"))

    settings = WorkflowSettings(_env_file=None)
    graph = build_graph(_with(FakeAgents(), diagnose=diagnose), settings, InMemorySaver())
    with pytest.raises(PausedError) as stop:
        graph.invoke(_live(), CONFIG)
    assert stop.value.kind == "model"
    assert graph.get_state(CONFIG).next == ("diagnose",)
    replay = build_graph(_with(FakeAgents(), diagnose=diagnose), settings)
    with pytest.raises(openai.APIConnectionError):
        replay.invoke(_start())


def test_a_bug_in_a_live_step_is_not_a_pause() -> None:
    def diagnose(state: IncidentState) -> dict[str, Any]:
        raise ValueError("a bug")

    graph = build_graph(_with(FakeAgents(), diagnose=diagnose), WorkflowSettings(_env_file=None))
    with pytest.raises(ValueError, match="a bug"):
        graph.invoke(_live())


def test_a_spent_budget_pauses_until_a_person_allows_more() -> None:
    fake = FakeAgents(auto_approve=False)
    spent = LLMCall(agent="triage", prompt_version="v1", model="m", cost_usd=0.06)
    graph = build_graph(fake.agents(), WorkflowSettings(_env_file=None), InMemorySaver())
    with pytest.raises(PausedError, match=r"cost budget reached: \$0.0600 of \$0.05") as stop:
        graph.invoke(_live().model_copy(update={"llm_calls": [spent]}), CONFIG)
    assert stop.value.kind == "budget" and fake.calls["triage"] == 0
    # a person allows one more budget: the incident continues where it stopped
    graph.update_state(CONFIG, {"allowances": 1})
    graph.invoke(None, CONFIG)
    assert fake.calls["triage"] == 1 and graph.get_state(CONFIG).interrupts


def test_the_step_limit_pauses_a_live_incident_and_an_allowance_extends_it() -> None:
    fake = FakeAgents(diagnosis=_diagnosis(enough=False), auto_approve=False)
    settings = WorkflowSettings(_env_file=None, max_investigation_loops=6, harness_max_steps=15)
    graph = build_graph(fake.agents(), settings, InMemorySaver())
    with pytest.raises(PausedError, match="step limit reached: 15 of 15") as stop:
        graph.invoke(_live(), CONFIG)
    assert stop.value.kind == "step_limit"
    graph.update_state(CONFIG, {"allowances": 1})
    graph.invoke(None, CONFIG)
    # 7 rounds (the loop bound of 6) and the proposal take 24 steps, inside the new limit of 30
    assert fake.calls["investigate"] == 7 and graph.get_state(CONFIG).interrupts


def test_a_pause_a_person_asked_for_is_taken_before_the_next_step() -> None:
    fake = FakeAgents(auto_approve=False)
    asked: list[str | None] = [None, None, "alice paused the incident"]

    def requested(state: IncidentState) -> str | None:
        return asked.pop(0) if asked else None

    graph = build_graph(
        fake.agents(), WorkflowSettings(_env_file=None), InMemorySaver(), pause_requested=requested
    )
    with pytest.raises(PausedError, match="alice paused the incident") as stop:
        graph.invoke(_live(), CONFIG)
    assert stop.value.kind == "manual"
    assert fake.calls["investigate"] == 1 and fake.calls["retrieve_knowledge"] == 0
    graph.invoke(None, CONFIG)
    assert fake.calls["triage"] == 1 and graph.get_state(CONFIG).interrupts


def test_a_paused_incident_handed_over_goes_to_escalate_without_running_the_step() -> None:
    fake = FakeAgents(diagnosis=_diagnosis(enough=False), auto_approve=False)
    settings = WorkflowSettings(_env_file=None, max_investigation_loops=6, harness_max_steps=15)
    graph = build_graph(fake.agents(), settings, InMemorySaver())
    with pytest.raises(PausedError):
        graph.invoke(_live(), CONFIG)
    calls = dict(fake.calls)
    graph.update_state(CONFIG, {"escalation_reason": "bob handed the incident over"})
    state = IncidentState.model_validate(graph.invoke(None, CONFIG))
    assert dict(fake.calls) == {**calls, "report": 1}
    assert state.outcome == "escalated"
    assert state.escalation_reason == "bob handed the incident over"
    assert state.proposal is not None and state.proposal.action == "escalate_to_human"

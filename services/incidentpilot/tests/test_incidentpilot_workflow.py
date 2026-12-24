"""The workflow graph with fake agents: every route, the loop bound, escalation and checkpoints."""

import json
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from psycopg import Connection, sql
from pydantic import BaseModel, SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from incidentpilot.workflow.checkpoint import SERIALIZER, postgres_checkpointer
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
        confidence=confidence,
        confirmed_facts=[Fact(statement="p95 rose on one endpoint", evidence_ids=["ev-1"])],
        ruled_out=[RuledOut(cause="pool too small", reason="pool not full", evidence_ids=["ev-1"])],
        enough_evidence=enough,
    )


def _proposal(action: str, params: dict[str, Any] | None = None) -> RemediationProposal:
    return RemediationProposal(
        action=action, params=params or {}, risk="low", expected_effect="latency recovers"
    )


class FakeAgents:
    """Scripted agents that count their calls."""

    def __init__(
        self,
        diagnosis: Diagnosis | None = None,
        proposal: RemediationProposal | None = None,
        recovered: bool = True,
        triage_gives_up: bool = False,
    ) -> None:
        self.calls: Counter[str] = Counter()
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
        return {"proposal": self._proposal}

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
        "verify",
        "report",
    ]
    assert state.approval_status == "not_requested"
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


def test_an_agent_that_gives_up_escalates_at_once() -> None:
    fake = FakeAgents(triage_gives_up=True)
    state = _run(fake)
    assert _nodes(state) == ["triage", "escalate", "report"]
    assert state.escalation_reason == "triage output did not parse twice"
    assert state.outcome == "escalated"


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


class _Admin(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    postgres_user: str = "incidentpilot"
    postgres_password: SecretStr = SecretStr("")


@pytest.fixture
def postgres_settings() -> Iterator[WorkflowSettings]:
    """A throwaway schema on the real Postgres, dropped afterwards."""
    admin = _Admin()
    settings = WorkflowSettings(
        incidentpilot_db_user=admin.postgres_user,
        incidentpilot_db_password=admin.postgres_password,
        workflow_schema=f"workflow_test_{uuid4().hex[:8]}",
    )
    schema = sql.Identifier(settings.workflow_schema)
    with Connection.connect(settings.conninfo(), autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        yield settings
        conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))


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

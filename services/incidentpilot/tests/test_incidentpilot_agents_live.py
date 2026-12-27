"""The workflow with the real model on dev bundles in replay (`.\\tasks.ps1 agent-check`, about
$0.05).

Needs Postgres, Qdrant with the index, Ollama and an OpenRouter key. Checks structure, not accuracy
(accuracy is Phase 7's job): every run ends with a cited diagnosis and a catalog proposal, or an
escalation with a reason, and a run killed mid-way finishes from its checkpoint in a new process.
"""

import json
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest
from incident_catalog import ACTIONS
from langchain_core.runnables import RunnableConfig

from incidentpilot.agents.build import build_agents
from incidentpilot.agents.tools import McpTools
from incidentpilot.harness.approvals import MemoryApprovals
from incidentpilot.harness.audit import MemoryAuditLog
from incidentpilot.knowledge.retrieve import Retriever
from incidentpilot.knowledge.settings import ROOT, KnowledgeSettings
from incidentpilot.knowledge.store import QdrantStore
from incidentpilot.llm import LLMClient, LLMSettings, chat_model
from incidentpilot.workflow.checkpoint import postgres_checkpointer
from incidentpilot.workflow.graph import build_graph
from incidentpilot.workflow.settings import WorkflowSettings
from incidentpilot.workflow.state import Alert, IncidentState

pytestmark = pytest.mark.agents
BUNDLES = ROOT / "datasets" / "output" / "bundles"
ALERTS = ("ApiHighLatency", "ApiHighErrorRate", "JobFailureRate")
MAX_COST_USD = 0.05


def _dev_bundle(alert: str) -> Path:
    splits: dict[str, str] = json.loads(
        (ROOT / "datasets" / "manifests" / "splits.json").read_text(encoding="utf-8")
    )
    for bundle_id, split in sorted(splits.items()):
        bundle = BUNDLES / bundle_id
        if split != "dev" or not bundle.exists():
            continue
        payload = json.loads((bundle / "alert.json").read_text(encoding="utf-8"))
        if Alert.from_webhook(payload).name == alert:
            return bundle
    raise LookupError(f"no dev bundle with {alert}")


def _start(bundle: Path, incident_id: str) -> IncidentState:
    payload = json.loads((bundle / "alert.json").read_text(encoding="utf-8"))
    return IncidentState(
        incident_id=incident_id,
        source="replay",
        bundle_id=bundle.name,
        alert=Alert.from_webhook(payload),
    )


def _config(incident_id: str) -> RunnableConfig:
    return {"configurable": {"thread_id": incident_id}}


def _check(final: IncidentState) -> None:
    assert final.report
    assert sum(c.cost_usd for c in final.llm_calls) < MAX_COST_USD
    if final.diagnosis is None or final.proposal is None:
        assert final.outcome == "escalated" and final.escalation_reason
        return
    ids = {e.id for e in final.evidence}
    cited = {i for f in final.diagnosis.confirmed_facts for i in f.evidence_ids}
    assert cited and cited <= ids
    assert final.diagnosis.ruled_out
    assert final.proposal.action in ACTIONS


@pytest.mark.parametrize("alert", ALERTS)
def test_dev_bundle_runs_end_to_end(alert: str) -> None:
    bundle = _dev_bundle(alert)
    # replay evaluation: approval is automatic and audited as such (decision 57)
    settings = WorkflowSettings(eval_auto_approve=True)
    llm_settings, knowledge = LLMSettings(), KnowledgeSettings()
    llm = LLMClient(llm_settings)
    store = QdrantStore(knowledge.qdrant_url, knowledge.qdrant_collection)
    incident_id = f"agent-check-{uuid.uuid4().hex[:8]}"
    try:
        agents = build_agents(
            chat_model(llm_settings),
            McpTools.replay(bundle),
            Retriever(store, llm),
            settings,
            MemoryAuditLog(),
            MemoryApprovals(),
        )
        with postgres_checkpointer(settings) as saver:
            graph = build_graph(agents, settings, saver)
            final = IncidentState.model_validate(
                graph.invoke(_start(bundle, incident_id), _config(incident_id))
            )
    finally:
        llm.close()
        store.close()
    _check(final)


def test_a_killed_run_finishes_from_its_checkpoint_in_a_new_process() -> None:
    bundle = _dev_bundle("ApiHighLatency")
    incident_id = f"agent-check-kill-{uuid.uuid4().hex[:8]}"
    command = [sys.executable, "-m", "incidentpilot.workflow.run", bundle.name]
    command += ["--incident-id", incident_id, "--auto-approve"]
    settings = WorkflowSettings()
    first = subprocess.Popen(  # noqa: S603 - our own module and a bundle id
        command,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            with postgres_checkpointer(settings) as saver:
                saved = saver.get_tuple(_config(incident_id))
            if saved is not None and saved.checkpoint["channel_values"].get("evidence"):
                break
            time.sleep(1)
        else:
            pytest.fail("the first process never finished its investigation")
    finally:
        first.kill()
        first.wait()
    with postgres_checkpointer(settings) as saver:
        saved = saver.get_tuple(_config(incident_id))
    assert saved is not None
    before = IncidentState.model_validate(saved.checkpoint["channel_values"])
    assert before.report is None

    subprocess.run(  # noqa: S603 - our own module and a bundle id
        [*command, "--resume"], check=True, capture_output=True, timeout=600
    )

    with postgres_checkpointer(settings) as saver:
        saved = saver.get_tuple(_config(incident_id))
    assert saved is not None
    final = IncidentState.model_validate(saved.checkpoint["channel_values"])
    assert [c.agent for c in final.llm_calls].count("triage") == 1
    assert [e.id for e in final.evidence][: len(before.evidence)] == [e.id for e in before.evidence]
    _check(final)

"""Execution end to end in one process: the execute step, the harness gate and the real
remediation MCP server with its executor. Only the HTTP targets (demo admin API, restart
endpoint) are fakes, and the MCP servers run in-process on a recorded bundle for their reads."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from incidentpilot.agents.execution import ExecutionAgent
from incidentpilot.agents.tools import McpTools
from incidentpilot.harness.approvals import MemoryApprovals, approval_id, new_approval
from incidentpilot.harness.audit import MemoryAuditLog
from incidentpilot.knowledge.settings import ROOT
from incidentpilot.workflow.state import Alert, IncidentState, RemediationProposal
from mcp_servers.execution import Executor
from mcp_servers.servers import build
from mcp_servers.sources.replay import ReplaySource

KEY = "test-signing-key"
NOW = datetime(2026, 12, 27, 9, 0, tzinfo=UTC)
PROPOSAL = RemediationProposal(
    action="set_db_pool_size", params={"pool_size": 20}, risk="low", expected_effect="ok"
)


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


@pytest.fixture
def admin_requests() -> list[httpx.Request]:
    return []


def _live_tools(seen: list[httpx.Request], key: str = KEY) -> McpTools:
    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"pool_size": 20})

    transport = httpx.MockTransport(handle)
    executor = Executor(
        key,
        Ledger(),
        httpx.Client(base_url="http://demo-api:8001", transport=transport),
        httpx.Client(base_url="http://fault-controller:8002", transport=transport),
        lambda: NOW,
    )
    # the servers read a recording, but execute_action goes to the executor: named live here
    # because the execute step sends nothing in replay mode
    return McpTools(dict(build(ReplaySource(_bundle()), 10, executor)), "live")


def _state() -> IncidentState:
    alert = Alert(
        name="ApiHighLatency",
        service="demo-api",
        signal="latency",
        summary="slow",
        starts_at="2026-12-27T08:55:00Z",
        fingerprint="f1",
    )
    return IncidentState(
        incident_id="inc-1",
        source="live",
        alert=alert,
        proposal=PROPOSAL,
        approval_status="approved",
        approval_id=approval_id("inc-1", PROPOSAL),
    )


def _approvals() -> MemoryApprovals:
    approvals = MemoryApprovals()
    opened = new_approval("inc-1", PROPOSAL, NOW, timedelta(minutes=15))
    approvals.save(opened.model_copy(update={"status": "approved"}))
    return approvals


def test_an_approved_action_runs_once_through_the_real_server(
    admin_requests: list[httpx.Request],
) -> None:
    tools, approvals, audit = _live_tools(admin_requests), _approvals(), MemoryAuditLog()
    agent = ExecutionAgent(tools, audit, approvals, lambda: NOW, KEY)
    update = agent(_state())
    assert "escalation_reason" not in update
    [request] = admin_requests
    assert (request.method, request.url.path) == ("PUT", "/admin/config/db-pool")
    record = approvals.get("apr-inc-1-v1")
    assert record is not None and record.status == "consumed"
    assert [e.outcome for e in audit.entries] == ["requested", "ok"]


def test_a_server_with_another_key_refuses_and_nothing_runs(
    admin_requests: list[httpx.Request],
) -> None:
    tools = _live_tools(admin_requests, key="the-server-key")
    agent = ExecutionAgent(tools, MemoryAuditLog(), _approvals(), lambda: NOW, KEY)
    update = agent(_state())
    assert "signature is not valid" in update["escalation_reason"]
    assert admin_requests == []

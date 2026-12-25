"""The harness: per-step tool allowlists, checked against the real MCP servers."""

import json
from pathlib import Path
from typing import Any

import pytest

from incidentpilot.agents.tools import McpTools, Mode, ToolResult
from incidentpilot.harness.allowlist import ALLOWED, READ_TOOLS, Step
from incidentpilot.harness.gate import StepTools
from incidentpilot.knowledge.settings import ROOT

BUNDLES = ROOT / "datasets" / "output" / "bundles"


class FakeTools:
    def __init__(self, names: list[str], mode: Mode = "replay") -> None:
        self.names, self.mode = names, mode
        self.called: list[str] = []

    def specs(self, servers: tuple[str, ...]) -> list[dict[str, Any]]:
        return [{"type": "function", "function": {"name": n}} for n in self.names]

    def call(self, tool: str, args: dict[str, Any]) -> ToolResult:
        self.called.append(tool)
        return ToolResult(True, {"tool": tool})


ALL = [*sorted(READ_TOOLS), "list_actions", "execute_action", "drop_everything"]


def _any_bundle() -> Path:
    splits: dict[str, str] = json.loads(
        (ROOT / "datasets" / "manifests" / "splits.json").read_text(encoding="utf-8")
    )
    for bundle_id, split in sorted(splits.items()):
        if split == "dev" and (BUNDLES / bundle_id).exists():
            return BUNDLES / bundle_id
    pytest.skip("no dev bundle on disk")


def test_allowlists_name_only_real_tools_and_cover_every_server_tool() -> None:
    tools = McpTools.replay(_any_bundle())
    listed = {s["function"]["name"] for s in tools.specs(("metrics", "logs", "platform"))}
    listed |= {s["function"]["name"] for s in tools.specs(("remediation",))}
    allowed = set().union(*ALLOWED.values())
    assert allowed == listed


def test_only_the_execution_step_may_execute_actions() -> None:
    assert [step for step, names in ALLOWED.items() if "execute_action" in names] == ["execution"]
    assert ALLOWED["triage"] == ALLOWED["diagnosis"] == ALLOWED["knowledge"] == frozenset()


@pytest.mark.parametrize("step", list(ALLOWED))
def test_a_step_lists_and_calls_only_its_own_tools(step: Step) -> None:
    fake = FakeTools(ALL)
    gate = StepTools(fake, step)
    assert {s["function"]["name"] for s in gate.specs()} == ALLOWED[step]
    for name in ALL:
        result = gate.call(name, {})
        assert result.ok == (name in ALLOWED[step])
    assert fake.called == [n for n in ALL if n in ALLOWED[step]]


def test_a_refusal_names_the_tool_and_keeps_the_mode() -> None:
    gate = StepTools(FakeTools(ALL, "live"), "investigation")
    assert gate.mode == "live"
    refused = gate.call("execute_action", {"action": "restart_service"})
    assert refused == ToolResult(False, {"error": "refused: execute_action is not allowed here"})

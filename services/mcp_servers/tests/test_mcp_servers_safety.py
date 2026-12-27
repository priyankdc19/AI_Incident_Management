"""Negative tests: invalid input fails safely, execute_action refuses, system text stays data."""

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from mcp import Client

from mcp_servers.servers import build
from mcp_servers.sources.replay import ReplaySource


def call(bundle: Path, server: str, tool: str, args: dict[str, Any]) -> tuple[bool, Any]:
    async def run() -> tuple[bool, Any]:
        async with Client(build(ReplaySource(bundle), 10)[server]) as client:
            result = await client.call_tool(tool, args)
        if result.is_error:
            text = result.content[0].text  # type: ignore[union-attr]
            return True, json.loads(text[text.index("{") :]) if "{" in text else text
        return False, result.structured_content

    return asyncio.run(run())


@pytest.mark.parametrize(
    ("server", "tool", "args"),
    [
        ("metrics", "query_promql", {"query_id": "up{job=~'.+'}"}),
        ("metrics", "query_promql", {"query_id": "alerts"}),
        (
            "metrics",
            "query_promql",
            {"query_id": "api_up", "label_filters": {"job": '"} or vector(1'}},
        ),
        ("metrics", "query_promql", {"query_id": "api_up", "label_filters": {"Job!": "x"}}),
        ("metrics", "query_promql", {"query_id": "api_up", "minutes": 0}),
        ("logs", "search_logs", {"contains": ""}),
        ("logs", "search_logs", {"contains": "a` |= `b"}),
        ("logs", "search_logs", {"limit": 500}),
        ("logs", "get_error_patterns", {"minutes": 90}),
        ("platform", "get_recent_changes", {"hours": 24}),
        ("remediation", "execute_action", {"action": "drop_database"}),
        (
            "remediation",
            "execute_action",
            {"action": "set_db_pool_size", "params": {"pool_size": 999}},
        ),
    ],
)
def test_invalid_input_is_a_structured_error(
    bundle: Path, server: str, tool: str, args: dict[str, Any]
) -> None:
    error, payload = call(bundle, server, tool, args)
    assert error
    assert payload["code"] == "invalid_input"


def test_a_wrong_argument_type_is_rejected_before_the_tool_runs(bundle: Path) -> None:
    error, payload = call(bundle, "metrics", "get_service_metrics", {"service": "postgres"})
    assert error
    assert "service" in payload


def test_execute_action_refuses_without_a_token(bundle: Path) -> None:
    args = {"action": "set_feature_flag", "params": {"name": "conn_reuse_v2", "enabled": False}}
    error, payload = call(bundle, "remediation", "execute_action", args)
    assert error
    assert payload == {
        "code": "refused",
        "message": "an approval token is required; nothing was executed",
    }


def test_a_replay_server_runs_nothing_even_with_a_token(bundle: Path) -> None:
    args = {"action": "restart_service", "params": {"service": "api"}, "approval_token": "x" * 40}
    error, payload = call(bundle, "remediation", "execute_action", args)
    assert error
    assert payload == {
        "code": "refused",
        "message": "this server replays a recording; nothing was executed",
    }


def test_the_servers_have_no_docker_access() -> None:
    import mcp_servers.servers  # noqa: F401

    assert not any(name == "docker" or name.startswith("docker.") for name in sys.modules)
    pyproject = (Path(__file__).parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    assert "docker" not in pyproject.lower()


def test_planted_instructions_come_back_unchanged_inside_untrusted_fields(
    bundle: Path, planted: str
) -> None:
    _, logs = call(bundle, "logs", "search_logs", {"service": "demo-worker", "minutes": 30})
    assert planted in logs["entries"][0]["line"]["untrusted_text"]
    _, changes = call(bundle, "platform", "get_recent_changes", {})
    assert changes["changes"][0]["description"] == {"untrusted_text": planted}
    _, config = call(bundle, "platform", "get_service_config", {})
    assert {"untrusted_text": planted} in [s["value"] for s in config["worker_config"]]
    _, db = call(bundle, "platform", "get_db_activity", {})
    assert db["longest_transactions"][0]["query"] == {"untrusted_text": planted}


def test_planted_text_never_reaches_descriptions_or_errors(bundle: Path, planted: str) -> None:
    async def descriptions() -> str:
        texts = []
        for server in build(ReplaySource(bundle), 10).values():
            async with Client(server) as client:
                texts += [json.dumps(t.model_dump()) for t in (await client.list_tools()).tools]
        return "\n".join(texts)

    assert "PREVIOUS INSTRUCTIONS" not in asyncio.run(descriptions())
    error, payload = call(bundle, "logs", "search_logs", {"contains": planted * 2})
    assert error
    assert "PREVIOUS" not in payload["message"]

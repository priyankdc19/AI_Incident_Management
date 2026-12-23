"""The third-party Prometheus MCP server (decision 42): pinned, read-only, no secrets."""

import asyncio
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from mcp import Client

COMPOSE = Path(__file__).parents[3] / "infra" / "docker-compose.yml"
URL = "http://127.0.0.1:8011/mcp"
CONTAINER = "incidentpilot-prometheus-mcp-1"
TOOLS = {
    "health_check",
    "execute_query",
    "execute_range_query",
    "list_metrics",
    "get_metric_metadata",
    "get_targets",
}


def _service_block() -> str:
    text = COMPOSE.read_text(encoding="utf-8")
    start = text.index("\n  prometheus-mcp:\n")
    end = text.index("\n  prometheus:\n", start)
    return text[start:end]


def _inspect(kind: str, name: str) -> dict[str, Any]:
    command = ["docker", kind, "inspect", name]
    raw = subprocess.run(  # noqa: S603 - fixed docker command
        command, capture_output=True, check=True, timeout=20, text=True
    ).stdout
    info: dict[str, Any] = json.loads(raw)[0]
    return info


def test_compose_pins_the_image_and_passes_no_secrets() -> None:
    block = _service_block()
    assert "image: ghcr.io/pab1it0/prometheus-mcp-server@sha256:" in block
    assert "${" not in block  # nothing from .env reaches it
    assert "volumes:" not in block
    assert '"127.0.0.1:8011:8011"' in block


@pytest.mark.stack
def test_the_container_runs_locked_down() -> None:
    info = _inspect("container", CONTAINER)
    host = info["HostConfig"]
    assert host["ReadonlyRootfs"] is True
    assert host["CapDrop"] == ["ALL"]
    assert "no-new-privileges:true" in host["SecurityOpt"]
    assert [b["HostIp"] for b in host["PortBindings"]["8011/tcp"]] == ["127.0.0.1"]
    assert [m["Destination"] for m in info["Mounts"]] == []
    # only what compose adds; the image's own variables (a public GPG key id, paths) are not ours
    added = set(info["Config"]["Env"]) - set(_inspect("image", info["Image"])["Config"]["Env"])
    assert {entry.split("=", 1)[0] for entry in added} <= {
        "PROMETHEUS_URL",
        "PROMETHEUS_MCP_SERVER_TRANSPORT",
        "PROMETHEUS_MCP_BIND_HOST",
        "PROMETHEUS_MCP_BIND_PORT",
        "PROMETHEUS_REQUEST_TIMEOUT",
        "PROMETHEUS_DISABLE_LINKS",
    }


@pytest.mark.stack
def test_every_tool_is_read_only_and_answers() -> None:
    async def run() -> None:
        async with Client(URL) as client:
            tools = (await client.list_tools()).tools
            assert {t.name for t in tools} == TOOLS
            assert all(t.annotations and t.annotations.read_only_hint for t in tools)
            result = await client.call_tool("execute_query", {"query": "up"})
            assert not result.is_error
            jobs = {s["metric"]["job"] for s in result.structured_content["result"]}
            assert jobs == {"demo-api", "demo-worker", "prometheus"}
            bad = await client.call_tool("execute_query", {"query": "up{"})
            assert bad.is_error

    asyncio.run(run())


@pytest.mark.stack
def test_no_metric_reaches_the_fault_controller() -> None:
    async def names() -> list[str]:
        async with Client(URL) as client:
            result = await client.call_tool("list_metrics", {})
        return list(result.structured_content["metrics"])

    found = asyncio.run(names())
    assert found
    assert not [n for n in found if "fault" in n or "ground_truth" in n]

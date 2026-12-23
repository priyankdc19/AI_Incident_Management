"""Against the running stack (`.\\tasks.ps1 mcp-check`): every tool over HTTP with a real MCP
client, and live output equal to replay output on the same captured data."""

import asyncio
import gzip
import json
import socket
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from incident_catalog.queries import QUERIES
from mcp import Client

from mcp_servers.app import create_app
from mcp_servers.servers import build
from mcp_servers.settings import Settings
from mcp_servers.sources import DbSample, Source
from mcp_servers.sources.base import LOGS_WINDOW
from mcp_servers.sources.live import LiveSource
from mcp_servers.sources.replay import ReplaySource

pytestmark = pytest.mark.stack

CALLS: list[tuple[str, str, dict[str, Any]]] = [
    ("metrics", "get_service_metrics", {"service": "demo-api"}),
    ("metrics", "get_service_metrics", {"service": "demo-worker"}),
    ("metrics", "query_promql", {"query_id": "api_request_rate", "minutes": 10}),
    ("metrics", "get_active_alerts", {}),
    ("metrics", "get_endpoint_breakdown", {}),
    ("metrics", "get_dependency_health", {}),
    ("logs", "search_logs", {"minutes": 30, "limit": 50}),
    ("logs", "search_logs", {"service": "demo-api", "level": "warning", "contains": "GET"}),
    ("logs", "get_error_patterns", {"minutes": 15}),
    ("platform", "get_recent_changes", {"hours": 2}),
    ("platform", "get_service_config", {}),
    ("platform", "get_db_activity", {}),
    ("remediation", "list_actions", {}),
]


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


async def _call(target: Any, tool: str, args: dict[str, Any]) -> Any:
    async with Client(target) as client:
        result = await client.call_tool(tool, args)
    assert not result.is_error, result.content
    return result.structured_content


def test_every_tool_answers_over_http_against_the_stack() -> None:
    settings = Settings()
    port = _free_port()
    app = create_app(build(LiveSource(settings), settings.tool_timeout_s), "127.0.0.1")
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.05)
    try:
        for name, tool, args in CALLS:
            url = f"http://127.0.0.1:{port}/{name}/mcp"
            result = asyncio.run(_call(url, tool, args))
            assert result.get("source", "live") == "live"
    finally:
        server.should_exit = True
        thread.join(timeout=10)


class _PinnedSample(LiveSource):
    """Live, except the database sample: a snapshot cannot be taken twice at the same moment."""

    def __init__(self, settings: Settings, at: datetime, sample: DbSample) -> None:
        super().__init__(settings, at)
        self._sample = sample

    def db_sample(self) -> DbSample:
        return self._sample


def _capture(live: Source, directory: Path) -> DbSample:
    """Write what the live source returns at its pinned moment as a bundle (Phase 3 format)."""
    directory.mkdir()
    now = live.now()
    metrics = {
        query_id: {
            "expr": expr,
            "result": {
                "resultType": "matrix",
                "result": [
                    {"metric": s.labels, "values": [[t, repr(v)] for t, v in s.points]}
                    for s in live.metric(query_id)
                ],
            },
        }
        for query_id, expr in QUERIES.items()
    }
    # A snapshot is taken now, after the pinned moment; stamp it with that moment so it is the
    # "latest sample at or before now()" for both sides.
    sample = live.db_sample().model_copy(update={"ts": now})
    files: dict[str, Any] = {
        "bundle.json": {"observed_at": now.isoformat()},
        "metrics.json": {"queries": metrics},
        "alerts_state.json": live.alerts(),
        "changes.json": [c.model_dump(mode="json") for c in live.changes()],
        "config.json": live.config().model_dump(mode="json"),
    }
    for name, body in files.items():
        (directory / name).write_text(json.dumps(body), encoding="utf-8")
    (directory / "db_activity.jsonl").write_text(sample.model_dump_json() + "\n", encoding="utf-8")
    with gzip.open(directory / "logs.jsonl.gz", "wt", encoding="utf-8") as file:
        for row in live.logs(now - LOGS_WINDOW):
            file.write(row.model_dump_json() + "\n")
    return sample


def test_replay_returns_what_live_returned_on_the_same_data(tmp_path: Path) -> None:
    settings = Settings()
    # a minute back, so Prometheus and Loki hold the whole window
    at = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=1)
    sample = _capture(LiveSource(settings, at), tmp_path / "captured")
    live = build(_PinnedSample(settings, at, sample), settings.tool_timeout_s)
    replay = build(ReplaySource(tmp_path / "captured"), settings.tool_timeout_s)
    for name, tool, args in CALLS:
        from_live = asyncio.run(_call(live[name], tool, args))
        from_replay = asyncio.run(_call(replay[name], tool, args))
        if "source" in from_live:
            assert (from_live.pop("source"), from_replay.pop("source")) == ("live", "replay")
        assert from_live == from_replay, f"{name}.{tool} {args}"

"""Every tool, called through a real MCP client on a recorded bundle (replay)."""

import asyncio
import json
from pathlib import Path
from typing import Any

from mcp import Client

from mcp_servers.servers import build
from mcp_servers.sources.replay import ReplaySource

TOOLS = {
    "metrics": {
        "get_service_metrics",
        "query_promql",
        "get_active_alerts",
        "get_endpoint_breakdown",
        "get_dependency_health",
    },
    "logs": {"search_logs", "get_error_patterns"},
    "platform": {"get_recent_changes", "get_service_config", "get_db_activity"},
    "remediation": {"list_actions", "execute_action"},
}


def call(bundle: Path, server: str, tool: str, args: dict[str, Any]) -> tuple[bool, Any]:
    """(is_error, structured content or the error payload)."""

    async def run() -> tuple[bool, Any]:
        async with Client(build(ReplaySource(bundle), 10)[server]) as client:
            result = await client.call_tool(tool, args)
        if result.is_error:
            text = result.content[0].text  # type: ignore[union-attr]
            return True, json.loads(text[text.index("{") :]) if "{" in text else text
        return False, result.structured_content

    return asyncio.run(run())


def test_every_server_lists_its_tools(bundle: Path) -> None:
    async def names(server: str) -> set[str]:
        async with Client(build(ReplaySource(bundle), 10)[server]) as client:
            return {tool.name for tool in (await client.list_tools()).tools}

    for server, expected in TOOLS.items():
        assert asyncio.run(names(server)) == expected


def test_results_say_they_come_from_replay(bundle: Path) -> None:
    error, result = call(bundle, "metrics", "get_active_alerts", {})
    assert not error
    assert result["source"] == "replay"
    assert result["observed_at"].startswith("2026-12-20T10:00:00")
    assert [a["name"] for a in result["alerts"]] == ["ApiHighErrorRate"]


def test_service_metrics_summarise_the_recent_change(bundle: Path) -> None:
    _, result = call(bundle, "metrics", "get_service_metrics", {"service": "demo-api"})
    pool = next(m for m in result["metrics"] if m["query_id"] == "db_pool_in_use")
    assert (pool["latest"], pool["min_10m"], pool["max_10m"], pool["median_30m"]) == (10, 1, 10, 1)
    cpu = [m for m in result["metrics"] if m["query_id"] == "process_cpu"]
    assert [m["labels"] for m in cpu] == [{}]


def test_endpoint_breakdown_separates_endpoints(bundle: Path) -> None:
    _, result = call(bundle, "metrics", "get_endpoint_breakdown", {})
    by_name = {e["endpoint"]: e for e in result["endpoints"]}
    assert by_name["/api/transfers"]["error_ratio"]["latest"] == 0.5
    assert by_name["/api/transfers"]["latency_p95_s"]["latest"] == 2.0
    assert by_name["/api/companies"]["error_ratio"]["latest"] == 0.0
    assert by_name["/api/companies"]["latency_p95_s"]["latest"] is None  # only NaN recorded


def test_dependency_health_counts_timeouts_as_failures(bundle: Path) -> None:
    _, result = call(bundle, "metrics", "get_dependency_health", {})
    assert result["error_ratio"]["latest"] == 0.2
    assert set(result["rate_by_status"]) == {"200", "timeout"}


def test_query_promql_filters_series_by_label(bundle: Path) -> None:
    args = {"query_id": "api_request_rate", "label_filters": {"status": "503"}, "minutes": 5}
    error, result = call(bundle, "metrics", "query_promql", args)
    assert not error
    assert [s["labels"] for s in result["series"]] == [
        {"endpoint": "/api/transfers", "status": "503"}
    ]
    assert len(result["series"][0]["points"]) == 21


def test_search_logs_newest_first_with_a_total(bundle: Path) -> None:
    args = {"service": "demo-api", "level": "error", "minutes": 5, "limit": 3}
    _, result = call(bundle, "logs", "search_logs", args)
    assert result["matched"] == 30
    times = [e["ts"] for e in result["entries"]]
    assert len(times) == 3 and times == sorted(times, reverse=True)


def test_error_patterns_mask_ids_and_compare_with_before(bundle: Path) -> None:
    _, result = call(bundle, "logs", "get_error_patterns", {"minutes": 5})
    top = result["patterns"][0]
    assert top["pattern"]["untrusted_text"] == "POST /api/transfers/<n> 503"
    assert (top["count"], top["count_before"]) == (30, 0)


def test_recent_changes_newest_first_within_hours(bundle: Path) -> None:
    _, result = call(bundle, "platform", "get_recent_changes", {"hours": 1})
    assert [c["kind"] for c in result["changes"]] == ["config_change", "flag_change"]


def test_service_config_reads_flags_and_worker_version(bundle: Path) -> None:
    _, result = call(bundle, "platform", "get_service_config", {})
    flags = {f["name"]["untrusted_text"]: f["enabled"] for f in result["feature_flags"]}
    assert flags == {"conn_reuse_v2": True, "fx_cached_rates": False}
    assert result["worker_config_version"] == 4


def test_unreachable_admin_api_is_a_structured_error(broken_config_bundle: Path) -> None:
    error, payload = call(broken_config_bundle, "platform", "get_service_config", {})
    assert error
    assert payload == {"code": "source_unavailable", "message": "the demo admin API did not answer"}


def test_db_activity_shows_who_blocks_whom(bundle: Path) -> None:
    _, result = call(bundle, "platform", "get_db_activity", {})
    assert result["sampled_at"].startswith("2026-12-20T09:59:50")
    blocked = result["blocked_sessions"]
    assert [(s["pid"], s["blocked_by"]) for s in blocked] == [(12, [11])]
    assert [s["pid"] for s in result["longest_transactions"]] == [11, 12]
    assert {"wait_event_type": "Lock", "wait_event": "transactionid", "count": 1} in result[
        "wait_events"
    ]


def test_list_actions_is_the_catalog(bundle: Path) -> None:
    _, result = call(bundle, "remediation", "list_actions", {})
    codes = {a["code"] for a in result["actions"]}
    assert {"restart_service", "set_feature_flag", "no_action_monitor"} <= codes

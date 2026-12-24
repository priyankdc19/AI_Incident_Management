"""An incident context from a replay bundle, built only from what an agent can see: the alert it
received and our MCP tools over the bundle (`replay`). A stand-in for the Phase 5 investigation.
"""

import asyncio
import json
from pathlib import Path
from typing import Any

from mcp import Client

from incidentpilot.knowledge.retrieve import IncidentContext
from mcp_servers.servers import build
from mcp_servers.sources.replay import ReplaySource

LARGE_TABLE_ROWS = 10_000


def _n(value: float | None) -> str:
    return "none" if value is None else f"{value:.3g}"


def _summary(s: dict[str, Any]) -> str:
    return (
        f"latest {_n(s['latest'])}, 10 min {_n(s['min_10m'])}-{_n(s['max_10m'])}, "
        f"30 min median {_n(s['median_30m'])}"
    )


def _moved(s: dict[str, Any]) -> bool:
    latest: float | None = s["latest"]
    median: float | None = s["median_30m"]
    if latest is None or median is None:
        return latest != median
    return abs(latest - median) > 0.5 * max(abs(median), 1e-3)


def lines(results: dict[str, Any], service: str) -> list[str]:
    """Evidence lines: what moved against its 30-minute median, new log patterns, changes, DB."""
    found: list[str] = []
    for metric in results["service_metrics"]["metrics"]:
        if _moved(metric):
            labels = ",".join(f"{k}={v}" for k, v in sorted(metric["labels"].items()))
            found.append(f"{metric['query_id']}{{{labels}}} {_summary(metric)}")
    for e in results["endpoints"]["endpoints"]:
        if _moved(e["error_ratio"]) or _moved(e["latency_p95_s"]):
            found.append(
                f"endpoint {e['endpoint']}: error ratio {_summary(e['error_ratio'])}; "
                f"p95 latency s {_summary(e['latency_p95_s'])}"
            )
    dependency = results["dependency"]
    if _moved(dependency["error_ratio"]) or _moved(dependency["latency_p95_s"]):
        found.append(
            f"FX provider: failure ratio {_summary(dependency['error_ratio'])}; "
            f"p95 latency s {_summary(dependency['latency_p95_s'])}"
        )
    for p in results["patterns"]["patterns"][:4]:
        found.append(
            f"log pattern ({p['service']}, {p['level']}): {p['pattern']['untrusted_text']} - "
            f"{p['count']} in 10 min, {p['count_before']} in the 10 min before"
        )
    for c in results["changes"]["changes"][:4]:
        found.append(
            f"change {c['occurred_at'][11:16]} {c['kind']}: {c['description']['untrusted_text']}"
        )
    db = results["db"]
    for s in db["blocked_sessions"][:3]:
        found.append(
            f"db session {s['pid']} ({s['application']}) waits on a lock held by {s['blocked_by']}"
        )
    for s in db["longest_transactions"][:2]:
        if (s["transaction_age_s"] or 0) > 5:
            found.append(
                f"db transaction open {s['transaction_age_s']:.0f} s ({s['application']}, "
                f"{s['state']})"
            )
    for w in db["wait_events"][:2]:
        found.append(f"db wait {w['wait_event_type']}/{w['wait_event']}: {w['count']} sessions")
    by_app: dict[str, int] = {}
    for c in db["connections"]:
        by_app[c["application"] or "unnamed"] = (
            by_app.get(c["application"] or "unnamed", 0) + c["count"]
        )
    found.append(
        "db connections by application: " + ", ".join(f"{a} {n}" for a, n in by_app.items())
    )
    for t in db["tables"]:
        if t["live_rows"] >= LARGE_TABLE_ROWS:  # small tables are always scanned sequentially
            found.append(
                f"table {t['table']} ({t['live_rows']} rows): {t['seq_scan']} seq scans, "
                f"{t['idx_scan']} index scans since start"
            )
    config = results["config"]
    if config is not None:
        found.append(
            f"config: db pool {config['db_pool_size']}, in-flight limit "
            f"{config['max_in_flight_requests']}, worker concurrency "
            f"{config['worker_concurrency']}, "
            f"worker config v{config['worker_config_version']} known good "
            f"{config['worker_config_known_good']}"
        )
    return found


async def _run(bundle: Path, service: str) -> dict[str, Any]:
    servers = build(ReplaySource(bundle), 10)
    calls: dict[str, tuple[str, str, dict[str, Any]]] = {
        "service_metrics": ("metrics", "get_service_metrics", {"service": service}),
        "endpoints": ("metrics", "get_endpoint_breakdown", {}),
        "dependency": ("metrics", "get_dependency_health", {}),
        "patterns": ("logs", "get_error_patterns", {"minutes": 10}),
        "changes": ("platform", "get_recent_changes", {"hours": 1}),
        "db": ("platform", "get_db_activity", {}),
        "config": ("platform", "get_service_config", {}),
    }
    results: dict[str, Any] = {}
    for key, (server, tool, args) in calls.items():
        async with Client(servers[server]) as client:
            result = await client.call_tool(tool, args)
        results[key] = None if result.is_error else result.structured_content
    return results


def context(bundle: Path) -> IncidentContext:
    alert = json.loads((bundle / "alert.json").read_text(encoding="utf-8"))["alerts"][0]
    service = alert["labels"]["service"]
    results = asyncio.run(_run(bundle, service))
    return IncidentContext(
        alert=alert["labels"]["alertname"],
        service=service,
        summary=alert["annotations"]["summary"],
        evidence=lines(results, service),
    )

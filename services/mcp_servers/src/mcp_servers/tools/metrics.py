"""Metrics tools: service health, allowlisted queries, alerts, endpoints and the FX dependency."""

import re
from datetime import datetime
from typing import Literal

from incident_catalog.queries import QUERIES
from pydantic import BaseModel

from mcp_servers.models import ErrorCode, Observed, ToolFailureError
from mcp_servers.sources import Series, Source
from mcp_servers.tools.series import Summary, combine, finite, summarise

Service = Literal["demo-api", "demo-worker"]

SERVICE_QUERIES: dict[str, list[str]] = {
    "demo-api": [
        "api_up",
        "api_error_ratio",
        "api_latency_p95_overall",
        "api_in_flight",
        "api_in_flight_limit",
        "db_pool_in_use",
        "db_pool_size",
        "process_cpu",
    ],
    "demo-worker": [
        "worker_up",
        "job_queue_depth",
        "jobs_processed_rate",
        "jobs_failed_rate",
        "reconciliation_mismatches",
        "process_cpu",
    ],
}
# Labels that only say where a series was scraped; they add nothing for the reader.
SCRAPE_LABELS = {"__name__", "instance", "job"}
LABEL_NAME = re.compile(r"^[a-z_]{1,32}$")
LABEL_VALUE = re.compile(r"^[A-Za-z0-9_./{}:-]{1,64}$")
QUERY_IDS = tuple(q for q in QUERIES if q != "alerts")


class MetricSummary(Summary):
    query_id: str
    labels: dict[str, str]


class ServiceMetrics(Observed):
    service: Service
    metrics: list[MetricSummary]


def _labels(series: Series) -> dict[str, str]:
    return {k: v for k, v in series.labels.items() if k not in SCRAPE_LABELS}


def service_metrics(source: Source, service: Service) -> ServiceMetrics:
    now = source.now()
    metrics = []
    for query_id in SERVICE_QUERIES[service]:
        for series in source.metric(query_id):
            if query_id == "process_cpu" and series.labels.get("job") != service:
                continue
            labels = _labels(series)
            metrics.append(
                MetricSummary(query_id=query_id, labels=labels, **dict(summarise(series, now)))
            )
    return ServiceMetrics(source=source.mode, observed_at=now, service=service, metrics=metrics)


class QuerySeries(BaseModel):
    labels: dict[str, str]
    points: list[tuple[float, float]]


class QueryResult(Observed):
    query_id: str
    expression: str
    series: list[QuerySeries]


def query_promql(
    source: Source, query_id: str, label_filters: dict[str, str], minutes: int
) -> QueryResult:
    """One allowlisted query; label filters select series and never reach PromQL text."""
    if query_id not in QUERY_IDS:
        raise ToolFailureError(ErrorCode.INVALID_INPUT, "query_id is not in the allowlist")
    for name, value in label_filters.items():
        if not LABEL_NAME.match(name) or not LABEL_VALUE.match(value):
            raise ToolFailureError(
                ErrorCode.INVALID_INPUT, "a label filter has an invalid name or value"
            )
    if not 1 <= minutes <= 30:
        raise ToolFailureError(ErrorCode.INVALID_INPUT, "minutes must be between 1 and 30")
    now = source.now()
    start = now.timestamp() - minutes * 60
    chosen = [
        QuerySeries(labels=_labels(s), points=[(t, v) for t, v in finite(s) if t >= start])
        for s in source.metric(query_id)
        if all(s.labels.get(k) == v for k, v in label_filters.items())
    ]
    return QueryResult(
        source=source.mode,
        observed_at=now,
        query_id=query_id,
        expression=QUERIES[query_id],
        series=chosen,
    )


class AlertState(BaseModel):
    name: str
    state: str
    active_at: datetime | None
    labels: dict[str, str]
    summary: str | None
    value: str | None


class ActiveAlerts(Observed):
    alerts: list[AlertState]


def active_alerts(source: Source) -> ActiveAlerts:
    alerts = [
        AlertState(
            name=a["labels"]["alertname"],
            state=a["state"],
            active_at=a.get("activeAt"),
            labels={k: v for k, v in a["labels"].items() if k != "alertname"},
            summary=a.get("annotations", {}).get("summary"),
            value=a.get("annotations", {}).get("value"),
        )
        for a in source.alerts()
    ]
    alerts.sort(key=lambda a: (a.name, a.state))
    return ActiveAlerts(source=source.mode, observed_at=source.now(), alerts=alerts)


def _ratio(part: Series, whole: Series) -> Series:
    totals = dict(finite(whole))
    parts = dict(finite(part))
    points = [(t, parts.get(t, 0.0) / total) for t, total in sorted(totals.items()) if total > 0]
    return Series(labels={}, points=points)


def _by(series: list[Series], label: str) -> dict[str, list[Series]]:
    grouped: dict[str, list[Series]] = {}
    for item in series:
        grouped.setdefault(item.labels.get(label, ""), []).append(item)
    return grouped


class EndpointHealth(BaseModel):
    endpoint: str
    request_rate: Summary
    error_ratio: Summary
    latency_p50_s: Summary
    latency_p95_s: Summary


class EndpointBreakdown(Observed):
    endpoints: list[EndpointHealth]


def endpoint_breakdown(source: Source) -> EndpointBreakdown:
    """Per endpoint: requests per second, share of 5xx answers, and p50/p95 latency."""
    now = source.now()
    rates = _by(source.metric("api_request_rate"), "endpoint")
    p50 = {s.labels.get("endpoint", ""): s for s in source.metric("api_latency_p50")}
    p95 = {s.labels.get("endpoint", ""): s for s in source.metric("api_latency_p95")}
    endpoints = []
    for endpoint in sorted(set(rates) | set(p95)):
        total = combine(rates.get(endpoint, []))
        errors = combine(
            [s for s in rates.get(endpoint, []) if s.labels.get("status", "")[:1] == "5"]
        )
        endpoints.append(
            EndpointHealth(
                endpoint=endpoint,
                request_rate=summarise(total, now),
                error_ratio=summarise(_ratio(errors, total), now),
                latency_p50_s=summarise(p50.get(endpoint), now),
                latency_p95_s=summarise(p95.get(endpoint), now),
            )
        )
    return EndpointBreakdown(source=source.mode, observed_at=now, endpoints=endpoints)


class DependencyHealth(Observed):
    dependency: str
    request_rate: Summary
    error_ratio: Summary
    latency_p95_s: Summary
    rate_by_status: dict[str, Summary]


def dependency_health(source: Source) -> DependencyHealth:
    """Calls from the API to the external FX rate provider: rate, failures and latency."""
    now = source.now()
    rates = _by(source.metric("dependency_request_rate"), "dependency").get("fx_provider", [])
    latency = _by(source.metric("dependency_latency_p95"), "dependency").get("fx_provider", [])
    total = combine(rates)
    failed = combine([s for s in rates if not s.labels.get("status", "").startswith("2")])
    return DependencyHealth(
        source=source.mode,
        observed_at=now,
        dependency="fx_provider",
        request_rate=summarise(total, now),
        error_ratio=summarise(_ratio(failed, total), now),
        latency_p95_s=summarise(latency[0] if latency else None, now),
        rate_by_status={s.labels.get("status", ""): summarise(s, now) for s in rates},
    )

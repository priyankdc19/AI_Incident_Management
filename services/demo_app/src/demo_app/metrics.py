"""Prometheus metrics. Names are fixed: alerts, MCP tools and datasets depend on them.

The API and the worker export separate registries, so neither publishes the other's metrics.
"""

from prometheus_client import (
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    ProcessCollector,
    disable_created_metrics,
)

disable_created_metrics()  # type: ignore[no-untyped-call]

API_REGISTRY = CollectorRegistry()
WORKER_REGISTRY = CollectorRegistry()
ProcessCollector(registry=API_REGISTRY)
ProcessCollector(registry=WORKER_REGISTRY)

FX_PROVIDER = "fx_provider"

HTTP_REQUEST_DURATION = Histogram(
    "http_request_duration_seconds",
    "API request duration",
    ["endpoint"],
    registry=API_REGISTRY,
)
HTTP_REQUESTS = Counter(
    "http_requests_total", "API requests", ["endpoint", "status"], registry=API_REGISTRY
)
HTTP_IN_FLIGHT = Gauge(
    "http_requests_in_flight", "API requests being served", registry=API_REGISTRY
)
HTTP_IN_FLIGHT_LIMIT = Gauge(
    "http_requests_in_flight_limit",
    "Requests in progress allowed before new ones get 503",
    registry=API_REGISTRY,
)
DB_POOL_IN_USE = Gauge(
    "db_pool_in_use", "Request-pool connections checked out", registry=API_REGISTRY
)
DB_POOL_SIZE = Gauge("db_pool_size", "Configured request-pool size", registry=API_REGISTRY)
DEPENDENCY_REQUEST_DURATION = Histogram(
    "dependency_request_duration_seconds",
    "Outgoing dependency call duration",
    ["dependency"],
    registry=API_REGISTRY,
)
DEPENDENCY_REQUESTS = Counter(
    "dependency_requests_total",
    "Outgoing dependency calls",
    ["dependency", "status"],
    registry=API_REGISTRY,
)

JOBS_PROCESSED = Counter(
    "jobs_processed_total", "Jobs completed", ["job_type"], registry=WORKER_REGISTRY
)
JOBS_FAILED = Counter("jobs_failed_total", "Jobs failed", ["job_type"], registry=WORKER_REGISTRY)
JOB_QUEUE_DEPTH = Gauge("job_queue_depth", "Jobs waiting in the queue", registry=WORKER_REGISTRY)
RECONCILIATION_MISMATCHES = Counter(
    "reconciliation_mismatches_total",
    "Mismatches found by reconciliation",
    registry=WORKER_REGISTRY,
)

# Labelled series start at zero so rate() works before the first event.
for _job_type in ("settlement", "reconciliation"):
    JOBS_PROCESSED.labels(_job_type)
    JOBS_FAILED.labels(_job_type)

"""The recorded PromQL query set: what bundles store and, from Phase 4, the metrics allowlist.

Live and replay run the same named expressions, so a replayed tool returns what the live one would
have. Changing this set after the full campaign means recording again (docs/DATASETS.md 3.2).
"""

API = 'job="demo-api"'
WORKER = 'job="demo-worker"'

QUERIES: dict[str, str] = {
    "api_up": f"up{{{API}}}",
    "worker_up": f"up{{{WORKER}}}",
    "api_request_rate": f"sum by (endpoint, status) (rate(http_requests_total{{{API}}}[1m]))",
    "api_error_ratio": (
        f'sum(rate(http_requests_total{{{API}, status=~"5.."}}[1m]))'
        f" / sum(rate(http_requests_total{{{API}}}[1m]))"
    ),
    "api_latency_p50": (
        "histogram_quantile(0.5, sum by (endpoint, le) "
        f"(rate(http_request_duration_seconds_bucket{{{API}}}[1m])))"
    ),
    "api_latency_p95": (
        "histogram_quantile(0.95, sum by (endpoint, le) "
        f"(rate(http_request_duration_seconds_bucket{{{API}}}[1m])))"
    ),
    "api_latency_p95_overall": (
        "histogram_quantile(0.95, sum by (le) "
        f"(rate(http_request_duration_seconds_bucket{{{API}}}[1m])))"
    ),
    "api_in_flight": f"http_requests_in_flight{{{API}}}",
    "api_in_flight_limit": f"http_requests_in_flight_limit{{{API}}}",
    "db_pool_in_use": f"db_pool_in_use{{{API}}}",
    "db_pool_size": f"db_pool_size{{{API}}}",
    "dependency_request_rate": (
        f"sum by (dependency, status) (rate(dependency_requests_total{{{API}}}[1m]))"
    ),
    "dependency_latency_p95": (
        "histogram_quantile(0.95, sum by (dependency, le) "
        f"(rate(dependency_request_duration_seconds_bucket{{{API}}}[1m])))"
    ),
    "process_cpu": (
        'sum by (job) (rate(process_cpu_seconds_total{job=~"demo-api|demo-worker"}[1m]))'
    ),
    "job_queue_depth": f"job_queue_depth{{{WORKER}}}",
    "jobs_processed_rate": f"sum by (job_type) (rate(jobs_processed_total{{{WORKER}}}[1m]))",
    "jobs_failed_rate": f"sum by (job_type) (rate(jobs_failed_total{{{WORKER}}}[1m]))",
    "reconciliation_mismatches": f"increase(reconciliation_mismatches_total{{{WORKER}}}[5m])",
    "alerts": "ALERTS",
}

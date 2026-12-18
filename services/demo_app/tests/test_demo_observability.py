import io
import json
import logging
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from prometheus_client import generate_latest

from demo_app.logging_setup import JsonFormatter
from demo_app.metrics import API_REGISTRY, WORKER_REGISTRY

API_METRICS = (
    "http_request_duration_seconds",
    "http_requests_total",
    "db_pool_in_use",
    "db_pool_size",
    "dependency_request_duration_seconds",
    "dependency_requests_total",
)
pytestmark = pytest.mark.usefixtures("reset_runtime_state")

WORKER_METRICS = (
    "jobs_processed_total",
    "jobs_failed_total",
    "job_queue_depth",
    "reconciliation_mismatches_total",
)


@pytest.fixture
def app_log() -> Iterator[io.StringIO]:
    """Capture the API's log lines exactly as the JSON handler writes them."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter("demo-api"))
    logger = logging.getLogger("demo_app.app")
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    yield stream
    logger.removeHandler(handler)


def _lines(stream: io.StringIO) -> list[dict[str, Any]]:
    return [json.loads(line) for line in stream.getvalue().splitlines()]


def test_api_exports_agreed_metrics(client: TestClient) -> None:
    client.get("/api/companies", params={"limit": 1})
    body = client.get("/metrics").text
    for name in API_METRICS:
        assert f"# TYPE {name} " in body
    assert 'http_requests_total{endpoint="/api/companies",status="200"}' in body
    assert "db_pool_size 5.0" in body


def test_metrics_use_route_templates_not_raw_paths(client: TestClient) -> None:
    client.get("/api/financials/3")
    body = client.get("/metrics").text
    assert 'endpoint="/api/financials/{company_id}"' in body
    assert 'endpoint="/api/financials/3"' not in body


def test_worker_metrics_are_separate_from_api_metrics() -> None:
    worker_body = generate_latest(WORKER_REGISTRY).decode()
    api_body = generate_latest(API_REGISTRY).decode()
    for name in WORKER_METRICS:
        assert f"# TYPE {name} " in worker_body
        assert f"# TYPE {name} " not in api_body


def test_request_log_is_json_with_trace_id(client: TestClient, app_log: io.StringIO) -> None:
    response = client.get("/api/financials/9999", headers={"X-Request-ID": "trace-123"})
    assert response.headers["X-Request-ID"] == "trace-123"
    line = _lines(app_log)[-1]
    assert line["service"] == "demo-api"
    assert line["level"] == "warning"
    assert line["trace_id"] == "trace-123"
    assert line["endpoint"] == "/api/financials/{company_id}"
    assert line["status"] == 404
    assert line["message"] == "GET /api/financials/9999 404"


def test_generated_trace_id_when_none_sent(client: TestClient) -> None:
    assert len(client.get("/health").headers["X-Request-ID"]) == 16


def test_pool_timeout_is_logged(
    client: TestClient, admin_headers: dict[str, str], app_log: io.StringIO
) -> None:
    client.put("/admin/config/db-pool", json={"pool_size": 1}, headers=admin_headers)
    db = client.app.state.db  # type: ignore[attr-defined]
    db.hold_connection()
    try:
        client.get("/api/companies")
    finally:
        db.release_held()
        client.put("/admin/config/db-pool", json={"pool_size": 5}, headers=admin_headers)
    messages = [line["message"] for line in _lines(app_log)]
    assert any(message.startswith("database connection unavailable") for message in messages)

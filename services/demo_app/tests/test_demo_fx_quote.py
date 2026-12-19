import io
import json
import logging
from collections.abc import Iterator
from decimal import Decimal

import httpx
import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from demo_app.app import create_app
from demo_app.fx_stub import current_rates
from demo_app.logging_setup import JsonFormatter
from demo_app.metrics import API_REGISTRY
from demo_app.settings import Settings

pytestmark = pytest.mark.usefixtures("reset_runtime_state")

FIXED_TIME = 1_700_000_000.0


class FakeProvider:
    """Stands in for the FX provider over HTTP; `mode` is ok, error or timeout."""

    def __init__(self) -> None:
        self.mode = "ok"

    def handle(self, request: httpx.Request) -> httpx.Response:
        if self.mode == "timeout":
            raise httpx.ReadTimeout("timed out", request=request)
        if self.mode == "error":
            return httpx.Response(503, json={"detail": "rate service unavailable"})
        base = request.url.params["base"]
        rates = {code: str(value) for code, value in current_rates(base, FIXED_TIME).items()}
        return httpx.Response(
            200, json={"base": base, "rates": rates, "as_of": "2026-12-18T10:00:00Z"}
        )


@pytest.fixture
def provider() -> FakeProvider:
    return FakeProvider()


@pytest.fixture
def fx_client(settings: Settings, engine: Engine, provider: FakeProvider) -> Iterator[TestClient]:
    app = create_app(settings, fx_transport=httpx.MockTransport(provider.handle))
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


def _quote(
    client: TestClient, to: str = "EUR", amount: str = "100.00", source: str = "USD"
) -> httpx2.Response:
    return client.get("/api/fx/quote", params={"from": source, "to": to, "amount": amount})


def _set_flag(client: TestClient, headers: dict[str, str], name: str) -> None:
    client.put(f"/admin/flags/{name}", json={"enabled": True}, headers=headers)


def test_live_quote(fx_client: TestClient) -> None:
    body = _quote(fx_client).json()
    rate = current_rates("USD", FIXED_TIME)["EUR"]
    assert body["source"] == "live"
    assert Decimal(body["rate"]) == rate
    assert Decimal(body["converted"]) == (100 * rate).quantize(Decimal("0.01"))


def test_quote_rejects_invalid_input(fx_client: TestClient) -> None:
    assert _quote(fx_client, to="XXX").status_code == 422
    assert _quote(fx_client, amount="0").status_code == 422
    assert fx_client.get("/api/fx/quote", params={"to": "EUR"}).status_code == 422


def _provider_calls(status: str) -> float:
    labels = {"dependency": "fx_provider", "status": status}
    return API_REGISTRY.get_sample_value("dependency_requests_total", labels) or 0.0


def test_provider_error_returns_502(fx_client: TestClient, provider: FakeProvider) -> None:
    before = _provider_calls("503")
    provider.mode = "error"
    assert _quote(fx_client).status_code == 502
    assert _provider_calls("503") == before + 1


def test_provider_timeout_returns_504(fx_client: TestClient, provider: FakeProvider) -> None:
    before = _provider_calls("timeout")
    provider.mode = "timeout"
    assert _quote(fx_client).status_code == 504
    assert _provider_calls("timeout") == before + 1


def test_cached_rates_flag_survives_provider_failure(
    fx_client: TestClient, provider: FakeProvider, admin_headers: dict[str, str]
) -> None:
    assert _quote(fx_client).status_code == 200
    provider.mode = "error"
    _set_flag(fx_client, admin_headers, "fx_cached_rates")
    response = _quote(fx_client)
    assert response.status_code == 200
    assert response.json()["source"] == "cached"


def test_cached_rates_without_cache_returns_503(
    fx_client: TestClient, admin_headers: dict[str, str]
) -> None:
    _set_flag(fx_client, admin_headers, "fx_cached_rates")
    assert _quote(fx_client).status_code == 503


def test_rounding_v2_fails_for_some_currencies(
    fx_client: TestClient, admin_headers: dict[str, str]
) -> None:
    _set_flag(fx_client, admin_headers, "fx_rounding_v2")
    assert _quote(fx_client, to="EUR").status_code == 200
    assert _quote(fx_client, to="GBP").status_code == 200
    assert _quote(fx_client, to="JPY").status_code == 500
    assert _quote(fx_client, to="CHF").status_code == 500
    assert _quote(fx_client, source="JPY", to="EUR").status_code == 500


def test_unhandled_error_is_logged_with_its_type(
    fx_client: TestClient, admin_headers: dict[str, str]
) -> None:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter("demo-api"))
    logger = logging.getLogger("demo_app.app")
    logger.addHandler(handler)
    try:
        _set_flag(fx_client, admin_headers, "fx_rounding_v2")
        assert _quote(fx_client, to="JPY").status_code == 500
    finally:
        logger.removeHandler(handler)
    errors = [json.loads(line) for line in stream.getvalue().splitlines()]
    unhandled = next(line for line in errors if line["message"] == "unhandled error")
    assert unhandled["error_type"] == "KeyError"
    assert "MINOR_UNITS_V2" in unhandled["stack"]

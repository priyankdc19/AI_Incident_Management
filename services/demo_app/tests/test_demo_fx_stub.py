import time
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from demo_app.fx_stub import CURRENCIES, FxStubSettings, create_stub_app, current_rates

CONTROL_KEY = "control-test-key"


@pytest.fixture
def stub() -> TestClient:
    return TestClient(create_stub_app(FxStubSettings(fx_stub_control_key=SecretStr(CONTROL_KEY))))


def _control(stub: TestClient, **body: float) -> int:
    response = stub.put("/control", json=body, headers={"X-Control-Key": CONTROL_KEY})
    return response.status_code


def test_rates_are_consistent_across_bases() -> None:
    now = 1_700_000_000.0
    usd, eur = current_rates("USD", now), current_rates("EUR", now)
    assert usd["USD"] == Decimal("1")
    assert abs(usd["EUR"] * eur["USD"] - 1) < Decimal("0.00001")
    assert set(usd) == set(CURRENCIES)


def test_rates_endpoint(stub: TestClient) -> None:
    body = stub.get("/rates", params={"base": "USD"}).json()
    assert body["base"] == "USD"
    assert abs(Decimal(body["rates"]["EUR"]) - Decimal("0.92")) < Decimal("0.01")


def test_rates_rejects_unknown_base(stub: TestClient) -> None:
    assert stub.get("/rates", params={"base": "XXX"}).status_code == 422


@pytest.mark.parametrize("headers", [{}, {"X-Control-Key": "wrong"}])
def test_control_requires_key(stub: TestClient, headers: dict[str, str]) -> None:
    assert stub.get("/control", headers=headers).status_code == 401
    assert stub.put("/control", json={}, headers=headers).status_code == 401


def test_control_refused_when_no_key_configured() -> None:
    stub = TestClient(create_stub_app(FxStubSettings(fx_stub_control_key=SecretStr(""))))
    assert stub.get("/control", headers={"X-Control-Key": ""}).status_code == 401


def test_error_rate_makes_rates_fail(stub: TestClient) -> None:
    assert _control(stub, error_rate=1.0) == 200
    assert stub.get("/rates", params={"base": "USD"}).status_code == 503
    assert _control(stub, error_rate=0.0) == 200
    assert stub.get("/rates", params={"base": "USD"}).status_code == 200


def test_delay_slows_rates(stub: TestClient) -> None:
    assert _control(stub, delay_seconds=0.3) == 200
    start = time.perf_counter()
    stub.get("/rates", params={"base": "USD"})
    assert time.perf_counter() - start >= 0.25  # Windows timers can wake a few ms early
    state = stub.get("/control", headers={"X-Control-Key": CONTROL_KEY}).json()
    assert state == {"delay_seconds": 0.3, "error_rate": 0.0}


def test_control_rejects_invalid_values(stub: TestClient) -> None:
    assert _control(stub, error_rate=1.5) == 422
    assert _control(stub, delay_seconds=-1) == 422

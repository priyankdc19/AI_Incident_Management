"""FX provider stub: stands in for an external exchange-rate service.

A keyed control endpoint can add delay or an error rate. Only the fault controller uses it.
"""

import asyncio
import math
import random
import secrets
import time
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Query, status
from pydantic import BaseModel, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

CURRENCIES = ("USD", "EUR", "GBP", "CHF", "JPY")
USD_RATES = {"USD": 1.0, "EUR": 0.92, "GBP": 0.79, "CHF": 0.88, "JPY": 151.3}
DRIFT = 0.002  # rates move by up to 0.2% over a ten-minute cycle


class FxStubSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    fx_stub_control_key: SecretStr = SecretStr("")
    fx_stub_host: str = "127.0.0.1"
    fx_stub_port: int = 8003


class ControlState(BaseModel):
    delay_seconds: float = Field(default=0.0, ge=0, le=30)
    error_rate: float = Field(default=0.0, ge=0, le=1)


class RatesOut(BaseModel):
    base: str
    rates: dict[str, Decimal]
    as_of: datetime


def _usd_rate(currency: str, now: float) -> float:
    phase = now / 600 + CURRENCIES.index(currency)
    return USD_RATES[currency] * (1 + DRIFT * math.sin(phase))


def current_rates(base: str, now: float) -> dict[str, Decimal]:
    base_rate = _usd_rate(base, now)
    return {
        currency: Decimal(str(round(_usd_rate(currency, now) / base_rate, 6)))
        for currency in CURRENCIES
    }


def create_stub_app(settings: FxStubSettings | None = None) -> FastAPI:
    settings = settings or FxStubSettings()
    app = FastAPI(title="FX rate provider (stub)")
    state = ControlState()
    rng = random.Random()  # noqa: S311 - simulated failures, not security

    def require_control_key(x_control_key: Annotated[str | None, Header()] = None) -> None:
        expected = settings.fx_stub_control_key.get_secret_value()
        if (
            not expected
            or x_control_key is None
            or not secrets.compare_digest(x_control_key, expected)
        ):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid control key")

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/rates")
    async def rates(base: Annotated[str, Query(pattern="^(USD|EUR|GBP|CHF|JPY)$")]) -> RatesOut:
        if state.delay_seconds:
            await asyncio.sleep(state.delay_seconds)
        if rng.random() < state.error_rate:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "rate service unavailable")
        return RatesOut(base=base, rates=current_rates(base, time.time()), as_of=datetime.now(UTC))

    @app.get("/control", dependencies=[Depends(require_control_key)])
    def read_control() -> ControlState:
        return state

    @app.put("/control", dependencies=[Depends(require_control_key)])
    def set_control(body: ControlState) -> ControlState:
        state.delay_seconds, state.error_rate = body.delay_seconds, body.error_rate
        return state

    return app

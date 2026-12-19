"""FX quotes: provider rates, an in-memory cache of the last good rates, and rounding."""

import logging
import threading
import time
from datetime import datetime
from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal

import httpx
from pydantic import BaseModel

from demo_app.metrics import DEPENDENCY_REQUEST_DURATION, DEPENDENCY_REQUESTS, FX_PROVIDER

logger = logging.getLogger(__name__)

CURRENCIES = ("USD", "EUR", "GBP", "CHF", "JPY")
# Minor units per currency for the v2 rounding rules.
MINOR_UNITS_V2 = {"USD": 2, "EUR": 2, "GBP": 2}


class FxProviderError(Exception):
    pass


class FxProviderTimeoutError(Exception):
    pass


class NoCachedRatesError(Exception):
    pass


class Rates(BaseModel):
    base: str
    rates: dict[str, Decimal]
    as_of: datetime


class Quote(BaseModel):
    from_currency: str
    to_currency: str
    amount: Decimal
    rate: Decimal
    converted: Decimal
    source: str
    as_of: datetime


class FxClient:
    def __init__(
        self, base_url: str, timeout_seconds: float, transport: httpx.BaseTransport | None = None
    ) -> None:
        self._http = httpx.Client(base_url=base_url, timeout=timeout_seconds, transport=transport)

    def rates(self, base: str) -> Rates:
        start = time.perf_counter()
        outcome = "error"
        try:
            response = self._http.get("/rates", params={"base": base})
            outcome = str(response.status_code)
            response.raise_for_status()
        except httpx.TimeoutException as exc:
            outcome = "timeout"
            logger.warning(
                "rate provider request timed out",
                extra={"fields": {"dependency": FX_PROVIDER, "base": base}},
            )
            raise FxProviderTimeoutError("rate provider timed out") from exc
        except httpx.HTTPError as exc:
            logger.warning(
                "rate provider request failed",
                extra={"fields": {"dependency": FX_PROVIDER, "base": base, "status": outcome}},
            )
            raise FxProviderError(f"rate provider request failed: {type(exc).__name__}") from exc
        finally:
            DEPENDENCY_REQUEST_DURATION.labels(FX_PROVIDER).observe(time.perf_counter() - start)
            DEPENDENCY_REQUESTS.labels(FX_PROVIDER, outcome).inc()
        return Rates.model_validate(response.json())

    def close(self) -> None:
        self._http.close()


class RateCache:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._rates: dict[str, Rates] = {}

    def put(self, rates: Rates) -> None:
        with self._lock:
            self._rates[rates.base] = rates

    def get(self, base: str) -> Rates:
        with self._lock:
            rates = self._rates.get(base)
        if rates is None:
            raise NoCachedRatesError(f"no cached rates for {base}")
        return rates


def _round(value: Decimal, from_currency: str, to_currency: str, rounding_v2: bool) -> Decimal:
    if rounding_v2:
        # v2 rounds to the coarser of the two currencies' minor units.
        places = min(MINOR_UNITS_V2[from_currency], MINOR_UNITS_V2[to_currency])
        return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_EVEN)
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def quote(
    client: FxClient,
    cache: RateCache,
    from_currency: str,
    to_currency: str,
    amount: Decimal,
    use_cached_rates: bool,
    rounding_v2: bool,
) -> Quote:
    if use_cached_rates:
        rates, source = cache.get(from_currency), "cached"
    else:
        rates, source = client.rates(from_currency), "live"
        cache.put(rates)
    rate = rates.rates[to_currency]
    return Quote(
        from_currency=from_currency,
        to_currency=to_currency,
        amount=amount,
        rate=rate,
        converted=_round(amount * rate, from_currency, to_currency, rounding_v2),
        source=source,
        as_of=rates.as_of,
    )

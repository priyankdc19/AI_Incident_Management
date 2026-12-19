"""Open-loop load generator for the demo API.

Requests are sent at a target arrival rate whatever the response time, so an overloaded API builds a
queue and latency grows as it would in production. The request sequence depends only on the seed.

The client is aiohttp: httpx used a whole CPU core at about 150-300 requests/s, so at the daily
peak the generator itself fell behind and stalled (decision 32). If the process is paused (the
laptop sleeps), missed arrivals are skipped and logged, not sent as one burst that looks like a
spike.

Usage:
    uv run python scripts/load.py                       # variable mode, runs until Ctrl+C
    uv run python scripts/load.py --mode steady --rate 100 --duration 300
    uv run python scripts/load.py --mode spike --spike-at 60 --spike-seconds 60 --spike-multiplier 3
"""

import argparse
import asyncio
import contextlib
import math
import random
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

import aiohttp

COMPANIES = 100
ACCOUNTS = 10_000
# Seeded accounts i and i + 500 hold the same currency (see demo_app.seed): valid transfer pairs.
SAME_CURRENCY_STRIDE = 500
CURRENCIES = ("USD", "EUR", "GBP", "CHF", "JPY")

# Share of requests per kind. "invalid" requests (404/422) are the normal baseline of client errors.
# Transactions dominate so that, at the daily peak, that endpoint gets more than its no-index
# capacity (about 75/s) while the whole API stays under its CPU limit (one process, about 200/s).
MIX = {
    "transactions": 0.60,
    "financials": 0.10,
    "quote": 0.10,
    "transfer": 0.08,
    "companies": 0.07,
    "job": 0.02,
    "invalid": 0.03,
}

# Variable mode: a daily traffic curve compressed into PERIOD_SECONDS, plus short random bursts.
PERIOD_SECONDS = 600.0
DAILY_SWING = 0.4
BURST_EVERY_SECONDS = 240.0
BURST_SECONDS = 20.0
BURST_MULTIPLIER = 1.25

# Further behind schedule than this means the process was paused, not busy: skip, do not catch up.
PAUSE_SECONDS = 2.0


@dataclass(frozen=True)
class Request:
    kind: str
    method: str
    path: str
    params: dict[str, str] = field(default_factory=dict)
    body: dict[str, Any] | None = None


class Profile:
    """Target arrival rate (requests per second) at `t` seconds after the start."""

    def __init__(self, args: argparse.Namespace, rng: random.Random) -> None:
        self.mode: str = args.mode
        self.base: float = args.rate
        self.spike: tuple[float, float, float] = (
            args.spike_at,
            args.spike_at + args.spike_seconds,
            args.spike_multiplier,
        )
        self.bursts: list[tuple[float, float]] = []
        if self.mode == "variable":
            start = rng.expovariate(1 / BURST_EVERY_SECONDS)
            while start < 7 * 24 * 3600:
                self.bursts.append((start, start + BURST_SECONDS))
                start += BURST_SECONDS + rng.expovariate(1 / BURST_EVERY_SECONDS)

    def rate(self, t: float) -> float:
        if self.mode == "steady":
            return self.base
        if self.mode == "spike":
            start, end, multiplier = self.spike
            return self.base * (multiplier if start <= t < end else 1.0)
        daily = 1 + DAILY_SWING * math.sin(2 * math.pi * t / PERIOD_SECONDS)
        burst = BURST_MULTIPLIER if any(s <= t < e for s, e in self.bursts) else 1.0
        return self.base * daily * burst


def next_request(rng: random.Random) -> Request:
    kind = rng.choices(list(MIX), weights=list(MIX.values()))[0]
    if kind == "transactions":
        account = rng.randint(1, ACCOUNTS)
        return Request(kind, "GET", f"/api/accounts/{account}/transactions", {"limit": "20"})
    if kind == "financials":
        return Request(kind, "GET", f"/api/financials/{rng.randint(1, COMPANIES)}")
    if kind == "quote":
        source, target = rng.sample(CURRENCIES, 2)
        amount = f"{rng.uniform(10, 5000):.2f}"
        return Request(
            kind, "GET", "/api/fx/quote", {"from": source, "to": target, "amount": amount}
        )
    if kind == "transfer":
        low = rng.randint(1, ACCOUNTS - SAME_CURRENCY_STRIDE)
        pair = [low, low + SAME_CURRENCY_STRIDE]
        rng.shuffle(pair)
        body = {
            "from_account_id": pair[0],
            "to_account_id": pair[1],
            "amount": f"{rng.uniform(1, 50):.2f}",
        }
        return Request(kind, "POST", "/api/transfers", body=body)
    if kind == "companies":
        return Request(kind, "GET", "/api/companies", {"limit": "20"})
    if kind == "job":
        body = {"job_type": "settlement", "company_id": rng.randint(1, COMPANIES)}
        return Request(kind, "POST", "/api/processing-jobs", body=body)
    return rng.choice(
        [
            Request(kind, "GET", f"/api/financials/{COMPANIES + rng.randint(1, 1000)}"),
            Request(kind, "GET", f"/api/accounts/{ACCOUNTS + rng.randint(1, 1000)}/transactions"),
            Request(kind, "GET", "/api/fx/quote", {"from": "USD", "to": "XXX"}),
        ]
    )


class Stats:
    def __init__(self) -> None:
        self.outcomes: Counter[str] = Counter()
        self.latencies: list[float] = []
        self.dropped = 0
        self.skipped = 0

    def record(self, outcome: str, seconds: float) -> None:
        self.outcomes[outcome] += 1
        self.latencies.append(seconds)

    def line(self, elapsed: float, window: float, target: float, in_flight: int) -> str:
        done = sum(self.outcomes.values())
        ordered = sorted(self.latencies)

        def pct(q: float) -> float:
            return ordered[min(len(ordered) - 1, int(q * len(ordered)))] * 1000 if ordered else 0.0

        server_errors = sum(n for k, n in self.outcomes.items() if k.startswith("5"))
        client_errors = sum(n for k, n in self.outcomes.items() if k.startswith("4"))
        failures = self.outcomes["timeout"] + self.outcomes["connection"]
        return (
            f"t={elapsed:6.0f}s target={target:6.1f}/s done={done / window:6.1f}/s "
            f"p50={pct(0.5):6.0f}ms p95={pct(0.95):6.0f}ms 5xx={server_errors} 4xx={client_errors} "
            f"failed={failures} in_flight={in_flight} dropped={self.dropped} skipped={self.skipped}"
        )


def skip_missed(
    next_at: float, now: float, profile: Profile, rng: random.Random
) -> tuple[float, int]:
    """Move the schedule past `now` without sending; return the next arrival and the skip count."""
    skipped = 0
    while next_at <= now:
        next_at += rng.expovariate(max(profile.rate(next_at), 0.01))
        skipped += 1
    return next_at, skipped


async def send(session: aiohttp.ClientSession, request: Request, stats: Stats) -> None:
    start = time.perf_counter()
    try:
        async with session.request(
            request.method, request.path, params=request.params, json=request.body
        ) as response:
            await response.read()
            outcome = str(response.status)
    except TimeoutError:
        outcome = "timeout"
    except aiohttp.ClientError:
        outcome = "connection"
    stats.record(outcome, time.perf_counter() - start)


async def run(args: argparse.Namespace) -> None:
    rng = random.Random(args.seed)
    profile = Profile(args, random.Random(args.seed + 1))
    connector = aiohttp.TCPConnector(limit=args.max_in_flight)
    timeout = aiohttp.ClientTimeout(total=args.timeout)
    async with aiohttp.ClientSession(
        args.base_url, connector=connector, timeout=timeout
    ) as session:
        in_flight: set[asyncio.Task[None]] = set()
        stats, total = Stats(), Stats()
        loop = asyncio.get_running_loop()
        started = loop.time()
        next_at, next_report = 0.0, args.report_every
        while args.duration <= 0 or next_at < args.duration:
            # Sleep until the next arrival, then send all that is due (Windows timers are coarse).
            await asyncio.sleep(max(0.0, started + next_at - loop.time()))
            now = loop.time() - started
            if now - next_at > PAUSE_SECONDS:
                behind = now - next_at
                next_at, skipped = skip_missed(next_at, now, profile, rng)
                stats.skipped += skipped
                total.skipped += skipped
                print(
                    f"paused: {behind:.0f} s behind schedule, skipped {skipped} arrivals",
                    flush=True,
                )
            while next_at <= now:
                if len(in_flight) >= args.max_in_flight:
                    stats.dropped += 1
                    total.dropped += 1
                else:
                    task = asyncio.create_task(send(session, next_request(rng), stats))
                    in_flight.add(task)
                    task.add_done_callback(in_flight.discard)
                next_at += rng.expovariate(max(profile.rate(next_at), 0.01))
            if now >= next_report:
                print(
                    stats.line(now, args.report_every, profile.rate(now), len(in_flight)),
                    flush=True,
                )
                total.outcomes.update(stats.outcomes)
                total.latencies += stats.latencies
                stats = Stats()
                while next_report <= now:
                    next_report += args.report_every
        await asyncio.gather(*in_flight)
        total.outcomes.update(stats.outcomes)
        total.latencies += stats.latencies
        elapsed = loop.time() - started
        print("total  " + total.line(elapsed, elapsed, args.rate, 0))
        print("outcomes", dict(sorted(total.outcomes.items())))


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--mode", choices=["steady", "variable", "spike"], default="variable")
    parser.add_argument("--rate", type=float, default=100.0, help="base requests per second")
    parser.add_argument("--duration", type=float, default=0, help="seconds; 0 runs until Ctrl+C")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--base-url", default="http://127.0.0.1:8001")
    parser.add_argument("--timeout", type=float, default=15.0)
    parser.add_argument("--max-in-flight", type=int, default=1000)
    parser.add_argument("--report-every", type=float, default=10.0)
    parser.add_argument("--spike-at", type=float, default=60.0)
    parser.add_argument("--spike-seconds", type=float, default=60.0)
    parser.add_argument("--spike-multiplier", type=float, default=2.0)
    return parser.parse_args(argv)


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(run(parse_args()))

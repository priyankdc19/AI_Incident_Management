import asyncio
import random
from collections import Counter

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from load import MIX, SAME_CURRENCY_STRIDE, Profile, next_request, parse_args, run, skip_missed


def _sequence(seed: int, n: int = 200) -> list[str]:
    rng = random.Random(seed)
    return [str(next_request(rng)) for _ in range(n)]


def test_same_seed_gives_same_requests() -> None:
    assert _sequence(7) == _sequence(7)
    assert _sequence(7) != _sequence(8)


def test_mix_matches_weights() -> None:
    rng = random.Random(1)
    kinds = Counter(next_request(rng).kind for _ in range(20_000))
    for kind, share in MIX.items():
        assert kinds[kind] / 20_000 == pytest.approx(share, abs=0.01)


def test_transfers_use_same_currency_pairs() -> None:
    rng = random.Random(3)
    transfers = [r for r in (next_request(rng) for _ in range(2_000)) if r.kind == "transfer"]
    assert transfers
    for transfer in transfers:
        assert transfer.body is not None
        accounts = {transfer.body["from_account_id"], transfer.body["to_account_id"]}
        assert max(accounts) - min(accounts) == SAME_CURRENCY_STRIDE


def test_steady_and_spike_profiles() -> None:
    steady = Profile(parse_args(["--mode", "steady", "--rate", "50"]), random.Random(0))
    assert steady.rate(0) == steady.rate(500) == 50
    spike_args = ["--mode", "spike", "--rate", "50", "--spike-at", "10", "--spike-seconds", "5"]
    spike = Profile(parse_args(spike_args), random.Random(0))
    assert [spike.rate(t) for t in (9, 10, 14.9, 15)] == [50, 100, 100, 50]


def test_variable_profile_stays_within_daily_swing_and_bursts() -> None:
    profile = Profile(parse_args(["--mode", "variable", "--rate", "100"]), random.Random(0))
    rates = [profile.rate(t) for t in range(0, 3600)]
    assert min(rates) == pytest.approx(60, abs=1)
    assert max(rates) <= 140 * 1.25 + 1e-9
    assert profile.bursts


def test_skip_missed_moves_past_a_pause_without_sending() -> None:
    profile = Profile(parse_args(["--mode", "steady", "--rate", "100"]), random.Random(0))
    next_at, skipped = skip_missed(10.0, 670.0, profile, random.Random(1))
    assert 670.0 < next_at < 671.0
    assert skipped == pytest.approx(66_000, rel=0.02)


async def _serve_and_load(argv: list[str]) -> list[str]:
    seen: list[str] = []

    async def handler(request: web.Request) -> web.Response:
        seen.append(request.path)
        return web.json_response({}, status=404 if "fx" in request.path else 200)

    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", handler)
    async with TestServer(app, port=0) as server:
        await run(parse_args([*argv, "--base-url", str(server.make_url("/"))]))
    return seen


def test_run_sends_the_requested_rate_and_reports(capsys: pytest.CaptureFixture[str]) -> None:
    argv = ["--mode", "steady", "--rate", "50", "--duration", "2", "--report-every", "1"]
    seen = asyncio.run(_serve_and_load(argv))
    assert 70 <= len(seen) <= 130
    out = capsys.readouterr().out
    assert "skipped=0" in out
    assert "outcomes {" in out
    assert "'200'" in out

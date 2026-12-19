"""The fault's own change event, decoys and background noise."""

import random
import time
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Engine, text

from demo_app.app import create_app as create_demo_app
from demo_app.settings import Settings as DemoSettings
from fault_controller.controller import (
    DECOY_SHARE,
    OWN_CHANGE_SHARE,
    FaultController,
    InjectRequest,
    draw_changes,
)
from fault_controller.fakes import FakeTraffic
from fault_controller.faults import CONFIG_AUTHOR, FAULTS, FaultType
from fault_controller.ground_truth import RunStore
from fault_controller.noise import NoiseGenerator
from fault_controller.noise_text import (
    DECOY_CHANGES,
    HARMLESS_FLAGS,
    ROUTINE_CHANGES,
    WARNING_REQUESTS,
)
from fault_controller.settings import Settings
from fault_controller.targets import Targets


def _events(engine: Engine) -> list[tuple[str, str, str]]:
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT kind, description, actor FROM change_events ORDER BY id"))
        return [(row.kind, row.description, row.actor) for row in rows]


CONFIG_FAULTS = [fault for fault in FaultType if FAULTS[fault].own_change is not None]
EXTERNAL_FAULTS = [fault for fault in FaultType if FAULTS[fault].own_change is None]


def test_config_and_external_faults_are_the_ones_the_spec_names() -> None:
    assert set(EXTERNAL_FAULTS) == {
        FaultType.API_DOWN,
        FaultType.LOCK_CONTENTION,
        FaultType.FX_PROVIDER_SLOW,
        FaultType.FX_PROVIDER_ERRORS,
        FaultType.BAD_INPUT_BATCH,
        FaultType.TRANSIENT_SPIKE,
    }


@pytest.mark.parametrize("fault_type", CONFIG_FAULTS)
def test_config_fault_can_record_its_own_neutral_event(
    controller: FaultController, store: RunStore, demo_engine: Engine, fault_type: FaultType
) -> None:
    run, _ = controller.inject(fault_type, InjectRequest(own_change_event=True, decoy=False))
    kind, description = FAULTS[fault_type].own_change  # type: ignore[misc]
    assert _events(demo_engine) == [(kind, description, CONFIG_AUTHOR)]
    stored = store.get(run.run_id)
    assert stored is not None
    assert stored.context == {
        "own_change_event": {"kind": kind, "description": description},
        "decoy": None,
    }


@pytest.mark.parametrize("fault_type", EXTERNAL_FAULTS)
def test_external_fault_never_records_its_own_event(
    controller: FaultController, demo_engine: Engine, fault_type: FaultType
) -> None:
    controller.inject(fault_type, InjectRequest(own_change_event=True, decoy=False))
    assert _events(demo_engine) == []


def test_decoy_is_recorded_minutes_before_the_run(
    controller: FaultController, store: RunStore, demo_engine: Engine
) -> None:
    request = InjectRequest(seed=4, own_change_event=False, decoy=True)
    run, _ = controller.inject(FaultType.WORKER_PAUSED, request)
    [event] = _events(demo_engine)
    assert event in DECOY_CHANGES
    with demo_engine.connect() as conn:
        occurred_at = conn.execute(text("SELECT occurred_at FROM change_events")).scalar_one()
    before = run.started_at - occurred_at
    assert timedelta(minutes=1) <= before <= timedelta(minutes=5, seconds=1)
    stored = store.get(run.run_id)
    assert stored is not None and stored.context["decoy"]["description"] == event[1]


def test_seeded_shares_of_own_events_and_decoys() -> None:
    draws = [draw_changes(seed) for seed in range(2_000)]
    own_share = sum(own for own, _, _, _ in draws) / len(draws)
    decoy_share = sum(decoy for _, decoy, _, _ in draws) / len(draws)
    assert abs(own_share - OWN_CHANGE_SHARE) < 0.05
    assert abs(decoy_share - DECOY_SHARE) < 0.05
    assert draw_changes(7) == draw_changes(7)


@pytest.fixture
def noise(targets: Targets) -> NoiseGenerator:
    return NoiseGenerator(targets, 0.01, 0.02)


def test_noise_change_writes_a_routine_event(noise: NoiseGenerator, demo_engine: Engine) -> None:
    noise.act("change", random.Random(1))
    [event] = _events(demo_engine)
    assert event in ROUTINE_CHANGES


def test_noise_flag_toggle_is_recorded_and_stop_restores_it(
    noise: NoiseGenerator, targets: Targets, demo_engine: Engine
) -> None:
    before = {name: targets.demo_db.flag(name) for name in HARMLESS_FLAGS}
    noise.act("flag", random.Random(2))
    changed = [name for name in HARMLESS_FLAGS if targets.demo_db.flag(name) != before[name]]
    assert len(changed) == 1
    [(kind, description, _)] = _events(demo_engine)
    state = "on" if not before[changed[0]] else "off"
    assert (kind, description) == ("flag_change", f"feature flag {changed[0]} set {state}")
    noise.start(seed=1)
    noise.stop()
    assert {name: targets.demo_db.flag(name) for name in HARMLESS_FLAGS} == before


def test_noise_warnings_send_ordinary_bad_requests(
    noise: NoiseGenerator, traffic: FakeTraffic
) -> None:
    noise.act("warnings", random.Random(3))
    allowed = {(method, path) for method, path, _ in WARNING_REQUESTS}
    assert traffic.requests and set(traffic.requests) <= allowed


def test_noise_runs_until_stopped(noise: NoiseGenerator, demo_engine: Engine) -> None:
    status = noise.start(seed=9)
    assert status.running and status.seed == 9
    assert noise.start(seed=10).seed == 9  # already running: unchanged
    deadline = time.monotonic() + 5
    while noise.status().actions < 5 and time.monotonic() < deadline:
        time.sleep(0.05)
    stopped = noise.stop()
    assert not stopped.running and stopped.actions >= 5


def test_noise_requests_are_all_rejected_by_the_real_api(
    settings: Settings, demo_engine: Engine
) -> None:
    """Warnings must be harmless: no noise request may succeed and change data."""
    demo_settings = DemoSettings(
        demo_db_name=settings.demo_db_name, demo_admin_api_key=SecretStr("unused")
    )
    with TestClient(create_demo_app(demo_settings)) as client:
        for method, path, body in WARNING_REQUESTS:
            response = client.request(method, path, json=body)
            assert 400 <= response.status_code < 500, (method, path, response.status_code)

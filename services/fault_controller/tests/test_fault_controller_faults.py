"""Each fault changes the demo app the way it should, and revert restores the healthy baseline."""

from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import Engine, text

from demo_app.models import TRANSACTIONS_INDEX
from demo_app.worker import WorkerConfig
from fault_controller.app import create_app
from fault_controller.controller import FaultController, InjectRequest
from fault_controller.fakes import FakeDocker, FakeFx
from fault_controller.faults import FAULTS, FaultType
from fault_controller.ground_truth import RunStatus, RunStore
from fault_controller.settings import Settings
from fault_controller.targets import Targets


def _scalar(engine: Engine, sql: str, **params: Any) -> Any:
    with engine.connect() as conn:
        return conn.execute(text(sql), params).scalar()


def _concurrency_limit(engine: Engine) -> Any:
    return _scalar(engine, "SELECT value FROM service_config WHERE key = 'max_in_flight_requests'")


def _concurrency(engine: Engine) -> Any:
    return _scalar(engine, "SELECT value FROM service_config WHERE key = 'worker_concurrency'")


def _flag(name: str) -> Callable[[Engine], Any]:
    return lambda engine: _scalar(
        engine, "SELECT enabled FROM feature_flags WHERE name = :name", name=name
    )


def _index_exists(engine: Engine) -> Any:
    return _scalar(
        engine, "SELECT count(*) FROM pg_indexes WHERE indexname = :name", name=TRANSACTIONS_INDEX
    )


# fault -> (read the affected value, healthy value, value check while the fault is active)
DB_FAULTS: dict[FaultType, tuple[Callable[[Engine], Any], Any, Callable[[Any], bool]]] = {
    FaultType.API_CONCURRENCY_LIMIT_TOO_LOW: (
        _concurrency_limit,
        None,
        lambda value: value in {"2", "3", "4"},
    ),
    FaultType.WORKER_PAUSED: (_concurrency, None, lambda value: value == "0"),
    FaultType.DB_CONNECTION_LEAK: (_flag("conn_reuse_v2"), False, lambda value: value is True),
    FaultType.BAD_FEATURE_FLAG: (_flag("fx_rounding_v2"), False, lambda value: value is True),
    FaultType.MISSING_INDEX: (_index_exists, 1, lambda value: value == 0),
}


@pytest.mark.parametrize("fault_type", list(DB_FAULTS))
def test_fault_changes_the_demo_app_and_revert_restores_it(
    controller: FaultController, demo_engine: Engine, fault_type: FaultType
) -> None:
    read, healthy, broken = DB_FAULTS[fault_type]
    assert read(demo_engine) == healthy
    run, created = controller.inject(fault_type, InjectRequest(seed=3))
    assert created
    assert broken(read(demo_engine))
    controller.revert(run.run_id)
    assert read(demo_engine) == healthy


def test_worker_bad_config_fails_validation_until_reverted(
    controller: FaultController, targets: Targets
) -> None:
    good = targets.demo_db.worker_config()["config"]
    run, _ = controller.inject(FaultType.WORKER_BAD_CONFIG, InjectRequest(seed=5))
    current = targets.demo_db.worker_config()
    assert not current["known_good"]
    with pytest.raises(ValidationError):
        WorkerConfig.model_validate(current["config"])
    controller.revert(run.run_id)
    restored = targets.demo_db.worker_config()
    assert restored["config"] == good and restored["known_good"]


def test_worker_bad_config_revert_after_the_fix_adds_nothing(
    controller: FaultController, targets: Targets
) -> None:
    run, _ = controller.inject(FaultType.WORKER_BAD_CONFIG, InjectRequest(seed=5))
    targets.demo_db.add_worker_config(run.previous["worker_config"], True, "remediation")
    version = targets.demo_db.worker_config()["version"]
    controller.revert(run.run_id)
    assert targets.demo_db.worker_config()["version"] == version


def test_fx_provider_slow_sets_delay_and_revert_undoes_the_fix_too(
    controller: FaultController, fx: FakeFx, targets: Targets
) -> None:
    run, _ = controller.inject(FaultType.FX_PROVIDER_SLOW, InjectRequest(seed=11))
    assert 2.0 <= fx.state["delay_seconds"] <= 9.0
    assert fx.state["delay_seconds"] == run.params["delay_seconds"]
    targets.demo_db.set_flag("fx_cached_rates", True)  # the correct fix
    controller.revert(run.run_id)
    assert fx.state == {"delay_seconds": 0.0, "error_rate": 0.0}
    assert targets.demo_db.flag("fx_cached_rates") is False


def test_api_down_stops_and_revert_starts_the_api(
    controller: FaultController, docker: FakeDocker
) -> None:
    run, _ = controller.inject(FaultType.API_DOWN, InjectRequest())
    controller.revert(run.run_id)
    assert docker.calls == [("stop", "demo-api"), ("start", "demo-api")]


@pytest.mark.parametrize("fault_type", list(FaultType))
def test_inject_and_revert_record_no_change_event(
    controller: FaultController, demo_engine: Engine, fault_type: FaultType
) -> None:
    run, _ = controller.inject(fault_type, InjectRequest(seed=1))
    controller.revert(run.run_id)
    assert _scalar(demo_engine, "SELECT count(*) FROM change_events") == 0


@pytest.mark.parametrize("fault_type", list(FaultType))
def test_variants_are_reproducible_from_the_seed(fault_type: FaultType) -> None:
    fault = FAULTS[fault_type]
    assert fault.params(42, None) == fault.params(42, None)


def test_seeds_give_different_variants() -> None:
    fault = FAULTS[FaultType.WORKER_BAD_CONFIG]
    assert len({fault.params(seed, None)["broken_field"] for seed in range(40)}) == 4


def test_override_replaces_a_drawn_parameter() -> None:
    fault = FAULTS[FaultType.WORKER_BAD_CONFIG]
    for field in ("batch_size", "lookback_quarters"):
        assert fault.params(1, {"broken_field": field}) == {"broken_field": field}


def test_expected_answer_is_recorded_with_the_run(
    controller: FaultController, store: RunStore
) -> None:
    run, _ = controller.inject(FaultType.API_CONCURRENCY_LIMIT_TOO_LOW, InjectRequest(seed=9))
    stored = store.get(run.run_id)
    assert stored is not None
    assert stored.expected_proposal.action == "set_api_concurrency_limit"
    assert stored.expected_proposal.params == {"limit": 32}
    assert f"limit {run.params['limit']}" in stored.expected_root_cause
    assert stored.seed == 9 and stored.previous == {"max_in_flight_requests": None}


def test_failed_inject_is_rolled_back(
    controller: FaultController, docker: FakeDocker, store: RunStore
) -> None:
    docker.fail = True
    with pytest.raises(RuntimeError):
        controller.inject(FaultType.API_DOWN, InjectRequest())
    assert store.active() == []
    assert docker.calls == [("start", "demo-api")]


def test_expired_runs_are_auto_reverted(
    store: RunStore, targets: Targets, demo_engine: Engine
) -> None:
    controller = FaultController(store, targets, auto_revert_seconds=0)
    run, _ = controller.inject(FaultType.WORKER_PAUSED, InjectRequest())
    reverted = controller.revert_expired()
    assert [r.run_id for r in reverted] == [run.run_id]
    assert reverted[0].status == RunStatus.AUTO_REVERTED
    assert _concurrency(demo_engine) is None


def test_unexpired_runs_are_left_alone(controller: FaultController) -> None:
    controller.inject(FaultType.WORKER_PAUSED, InjectRequest())
    assert controller.revert_expired() == []


def test_startup_reverts_runs_left_active(
    settings: Settings, store: RunStore, targets: Targets, demo_engine: Engine
) -> None:
    crashed = FaultController(store, targets, auto_revert_seconds=900)
    run, _ = crashed.inject(FaultType.BAD_FEATURE_FLAG, InjectRequest())
    restarted = FaultController(store, targets, auto_revert_seconds=900)
    with TestClient(create_app(settings, restarted)):
        pass
    finished = store.get(run.run_id)
    assert finished is not None and finished.status == RunStatus.AUTO_REVERTED
    assert _flag("fx_rounding_v2")(demo_engine) is False

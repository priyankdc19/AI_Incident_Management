"""Each fault changes the demo app the way it should, and revert restores the healthy baseline."""

from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from incident_catalog import Proposal
from pydantic import ValidationError
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from demo_app.models import TRANSACTIONS_INDEX
from demo_app.worker import WorkerConfig, reconcile
from fault_controller.app import create_app
from fault_controller.controller import FaultController, InjectRequest
from fault_controller.fakes import FakeDocker, FakeFx, FakeTraffic
from fault_controller.faults import FAULTS, FaultType
from fault_controller.ground_truth import FaultRun, RunStatus, RunStore
from fault_controller.settings import Settings
from fault_controller.targets import Targets


def _expected(run: FaultRun) -> Proposal:
    assert run.expected_proposal is not None
    return run.expected_proposal


def _scalar(engine: Engine, sql: str, **params: Any) -> Any:
    with engine.connect() as conn:
        return conn.execute(text(sql), params).scalar()


def _row(engine: Engine, sql: str, **params: Any) -> Any:
    with engine.connect() as conn:
        return tuple(conn.execute(text(sql), params).one())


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
def test_without_own_event_or_decoy_nothing_is_recorded(
    controller: FaultController, demo_engine: Engine, fault_type: FaultType
) -> None:
    quiet = InjectRequest(seed=1, own_change_event=False, decoy=False)
    run, _ = controller.inject(fault_type, quiet)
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
    assert _expected(stored).action == "set_api_concurrency_limit"
    assert _expected(stored).params == {"limit": 32}
    assert f"limit {run.params['limit']}" in str(stored.expected_root_cause)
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


def test_fx_provider_errors_sets_error_rate_and_revert_undoes_the_fix_too(
    controller: FaultController, fx: FakeFx, targets: Targets
) -> None:
    run, _ = controller.inject(FaultType.FX_PROVIDER_ERRORS, InjectRequest(seed=2))
    assert 0.8 <= fx.state["error_rate"] <= 1.0
    assert _expected(run).params == {"name": "fx_cached_rates", "enabled": True}
    targets.demo_db.set_flag("fx_cached_rates", True)
    controller.revert(run.run_id)
    assert fx.state == {"delay_seconds": 0.0, "error_rate": 0.0}
    assert targets.demo_db.flag("fx_cached_rates") is False


def _lock_free(engine: Engine, account_id: int) -> bool:
    with engine.begin() as conn:
        conn.execute(text("SET LOCAL lock_timeout = '200ms'"))
        try:
            conn.execute(
                text("SELECT id FROM accounts WHERE id = :id FOR UPDATE"), {"id": account_id}
            )
        except DBAPIError:
            return False
    return True


def test_lock_contention_holds_row_locks_from_a_plain_named_session(
    controller: FaultController, store: RunStore, demo_engine: Engine
) -> None:
    run, _ = controller.inject(
        FaultType.LOCK_CONTENTION, InjectRequest(params={"locked_share": 1.0})
    )
    assert not _lock_free(demo_engine, 1)
    pid = run.previous["blocking_pid"]
    session = _row(
        demo_engine,
        "SELECT a.application_name, a.state, r.rolsuper FROM pg_stat_activity a "
        "JOIN pg_roles r ON r.rolname = a.usename WHERE a.pid = :pid",
        pid=pid,
    )
    assert session == ("reporting-batch", "idle in transaction", False)
    assert _expected(run).action == "terminate_blocking_session"
    assert _expected(run).params == {"pid": pid}
    stored = store.get(run.run_id)
    assert stored is not None and _expected(stored).params == {"pid": pid}
    controller.revert(run.run_id)
    assert _lock_free(demo_engine, 1)


def test_lock_contention_revert_after_the_session_was_ended(
    controller: FaultController, demo_engine: Engine
) -> None:
    run, _ = controller.inject(FaultType.LOCK_CONTENTION, InjectRequest(seed=1))
    _scalar(demo_engine, "SELECT pg_terminate_backend(:pid)", pid=run.previous["blocking_pid"])
    assert controller.revert(run.run_id).status == RunStatus.REVERTED
    assert _lock_free(demo_engine, 1)


def test_lock_contention_locks_only_the_drawn_share(
    controller: FaultController, demo_engine: Engine
) -> None:
    controller.inject(FaultType.LOCK_CONTENTION, InjectRequest(params={"locked_share": 0.5}))
    accounts = _scalar(demo_engine, "SELECT count(*) FROM accounts")
    assert not _lock_free(demo_engine, accounts // 2)
    assert _lock_free(demo_engine, accounts)


@pytest.mark.parametrize("form", ["negative_amount", "unknown_kind", "unbalanced_transfer"])
def test_bad_input_batch_fails_reconciliation_and_revert_removes_it(
    controller: FaultController, demo_engine: Engine, form: str
) -> None:
    with demo_engine.begin() as conn:
        assert reconcile(conn)["mismatches"] == 0
    rows_before = _scalar(demo_engine, "SELECT count(*) FROM transactions")
    run, _ = controller.inject(
        FaultType.BAD_INPUT_BATCH, InjectRequest(params={"form": form, "rows": 4})
    )
    assert len(run.previous["inserted_ids"]) == 4
    assert _expected(run).action == "escalate_to_human"
    with demo_engine.begin() as conn:
        # Rolled back: the next real reconciliation still sees the rows.
        assert reconcile(conn)["mismatches"] >= 1
        conn.rollback()
    controller.revert(run.run_id)
    assert _scalar(demo_engine, "SELECT count(*) FROM transactions") == rows_before


def test_transient_spike_starts_a_burst_and_revert_stops_it(
    controller: FaultController, traffic: FakeTraffic, demo_engine: Engine
) -> None:
    run, _ = controller.inject(FaultType.TRANSIENT_SPIKE, InjectRequest(seed=8))
    accounts = _scalar(demo_engine, "SELECT count(*) FROM accounts")
    assert traffic.burst == (run.params["extra_rate"], run.params["seconds"], accounts)
    assert _expected(run).action == "no_action_monitor"
    controller.revert(run.run_id)
    assert traffic.burst is None

from typing import get_args

import pytest
from incident_catalog import ACTIONS, ActionKind, Proposal, Target, matches, request_for
from incident_catalog.actions import (
    ConcurrencyLimitParams,
    PoolSizeParams,
    ServiceParams,
    WorkerConcurrencyParams,
)
from pydantic import BaseModel, ValidationError

from demo_app.schemas import ConcurrencyIn, ConcurrencyLimitIn, PoolSizeIn
from fault_controller.app import RESTARTABLE_SERVICES


def test_catalog_has_exactly_the_spec_actions() -> None:
    assert set(ACTIONS) == {
        "restart_service",
        "set_db_pool_size",
        "set_api_concurrency_limit",
        "set_feature_flag",
        "restore_worker_config",
        "set_worker_concurrency",
        "recreate_index",
        "terminate_blocking_session",
        "escalate_to_human",
        "no_action_monitor",
    }
    no_call = {code for code, action in ACTIONS.items() if action.target is Target.NONE}
    assert no_call == {"escalate_to_human", "no_action_monitor"}
    assert {a.kind for a in ACTIONS.values() if a.target is Target.NONE} == {
        ActionKind.ESCALATE,
        ActionKind.MONITOR,
    }


@pytest.mark.parametrize(
    ("action", "params"),
    [
        ("teleport_service", {}),
        ("restart_service", {"service": "postgres"}),
        ("restart_service", {}),
        ("set_worker_concurrency", {"concurrency": 0}),
        ("set_db_pool_size", {"pool_size": 500}),
        ("set_feature_flag", {"name": "x; drop table", "enabled": False}),
        ("terminate_blocking_session", {"pid": -1}),
        ("escalate_to_human", {"reason": "anything"}),
    ],
)
def test_invalid_proposals_are_rejected(action: str, params: dict[str, object]) -> None:
    with pytest.raises((ValueError, ValidationError)):
        Proposal(action=action, params=params)


def test_requests_put_path_params_in_the_path_and_the_rest_in_the_body() -> None:
    flag = request_for(Proposal(action="set_feature_flag", params={"name": "f1", "enabled": False}))
    assert flag is not None
    assert (flag.target, flag.method, flag.path, flag.body) == (
        Target.ADMIN_API,
        "PUT",
        "/admin/flags/f1",
        {"enabled": False},
    )
    restart = request_for(Proposal(action="restart_service", params={"service": "worker"}))
    assert restart is not None
    assert (restart.target, restart.path, restart.body) == (
        Target.RESTART_ENDPOINT,
        "/ops/restart/worker",
        None,
    )
    assert request_for(Proposal(action="escalate_to_human")) is None


def test_matching_is_exact_except_for_minimum_params() -> None:
    expected = Proposal(action="set_api_concurrency_limit", params={"limit": 32})
    assert matches(expected, Proposal(action="set_api_concurrency_limit", params={"limit": 64}))
    assert matches(expected, Proposal(action="set_api_concurrency_limit", params={"limit": 16}))
    assert not matches(expected, Proposal(action="set_api_concurrency_limit", params={"limit": 8}))
    assert not matches(expected, Proposal(action="set_db_pool_size", params={"pool_size": 32}))
    flag = Proposal(action="set_feature_flag", params={"name": "f1", "enabled": False})
    assert matches(flag, flag)
    assert not matches(
        flag, Proposal(action="set_feature_flag", params={"name": "f2", "enabled": False})
    )
    assert not matches(
        flag, Proposal(action="set_feature_flag", params={"name": "f1", "enabled": True})
    )


def _bounds(model: type[BaseModel], name: str) -> tuple[int, int]:
    metadata = model.model_fields[name].metadata
    low = next(m.ge for m in metadata if hasattr(m, "ge"))
    high = next(m.le for m in metadata if hasattr(m, "le"))
    return low, high


@pytest.mark.parametrize(
    ("catalog", "admin", "name", "admin_name"),
    [
        (PoolSizeParams, PoolSizeIn, "pool_size", "pool_size"),
        (ConcurrencyLimitParams, ConcurrencyLimitIn, "limit", "limit"),
        (WorkerConcurrencyParams, ConcurrencyIn, "concurrency", "concurrency"),
    ],
)
def test_catalog_bounds_are_within_the_admin_api(
    catalog: type[BaseModel], admin: type[BaseModel], name: str, admin_name: str
) -> None:
    low, high = _bounds(catalog, name)
    admin_low, admin_high = _bounds(admin, admin_name)
    assert admin_low <= low <= high <= admin_high


def test_restart_services_match_the_restart_endpoint_allowlist() -> None:
    allowed = set(get_args(ServiceParams.model_fields["service"].annotation))
    assert allowed == set(RESTARTABLE_SERVICES)

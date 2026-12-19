"""HTTP API: keys, key separation, the restart allowlist, idempotent inject and revert."""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from fault_controller.fakes import FakeDocker
from fault_controller.settings import Settings

FAULT_ENDPOINTS = [
    ("post", "/faults/api_down/inject"),
    ("post", f"/faults/{uuid4()}/revert"),
    ("get", "/faults/active"),
]
OPS_ENDPOINTS = [("post", "/ops/restart/api")]


@pytest.mark.parametrize(("method", "path"), FAULT_ENDPOINTS + OPS_ENDPOINTS)
@pytest.mark.parametrize("headers", [{}, {"X-API-Key": "wrong"}])
def test_every_endpoint_needs_a_valid_key(
    client: TestClient, method: str, path: str, headers: dict[str, str]
) -> None:
    response = client.request(method, path, headers=headers, json={})
    assert response.status_code == 401


@pytest.mark.parametrize(("method", "path"), FAULT_ENDPOINTS)
def test_ops_key_cannot_call_fault_endpoints(
    client: TestClient, ops_headers: dict[str, str], method: str, path: str
) -> None:
    assert client.request(method, path, headers=ops_headers, json={}).status_code == 401


def test_fault_key_cannot_restart_services(
    client: TestClient, fault_headers: dict[str, str], docker: FakeDocker
) -> None:
    assert client.post("/ops/restart/api", headers=fault_headers).status_code == 401
    assert docker.calls == []


def test_health_needs_no_key(client: TestClient) -> None:
    assert client.get("/health").json() == {"status": "ok"}


@pytest.mark.parametrize(("service", "container"), [("api", "demo-api"), ("worker", "demo-worker")])
def test_restart_allowlisted_service(
    client: TestClient,
    ops_headers: dict[str, str],
    docker: FakeDocker,
    service: str,
    container: str,
) -> None:
    response = client.post(f"/ops/restart/{service}", headers=ops_headers)
    assert response.json() == {"service": service, "restarted": True}
    assert docker.calls == [("restart", container)]


@pytest.mark.parametrize("service", ["postgres", "fault-controller", "demo-api", "fx-stub"])
def test_restart_refuses_services_outside_the_allowlist(
    client: TestClient, ops_headers: dict[str, str], docker: FakeDocker, service: str
) -> None:
    assert client.post(f"/ops/restart/{service}", headers=ops_headers).status_code == 403
    assert docker.calls == []


def test_inject_twice_returns_the_same_run(
    client: TestClient, fault_headers: dict[str, str], docker: FakeDocker
) -> None:
    first = client.post("/faults/api_down/inject", headers=fault_headers, json={"seed": 7})
    second = client.post("/faults/api_down/inject", headers=fault_headers, json={"seed": 8})
    assert (first.status_code, second.status_code) == (201, 200)
    assert second.json()["run_id"] == first.json()["run_id"]
    assert docker.calls == [("stop", "demo-api")]
    active = client.get("/faults/active", headers=fault_headers).json()
    assert [run["run_id"] for run in active] == [first.json()["run_id"]]


def test_a_second_fault_is_refused_while_one_is_active(
    client: TestClient, fault_headers: dict[str, str]
) -> None:
    client.post("/faults/api_down/inject", headers=fault_headers, json={})
    response = client.post("/faults/worker_paused/inject", headers=fault_headers, json={})
    assert response.status_code == 409


def test_revert_twice_changes_nothing(
    client: TestClient, fault_headers: dict[str, str], docker: FakeDocker
) -> None:
    run = client.post("/faults/api_down/inject", headers=fault_headers, json={}).json()
    first = client.post(f"/faults/{run['run_id']}/revert", headers=fault_headers).json()
    second = client.post(f"/faults/{run['run_id']}/revert", headers=fault_headers).json()
    assert first["status"] == "reverted" and first["ended_at"] is not None
    assert second == first
    assert docker.calls == [("stop", "demo-api"), ("start", "demo-api")]
    assert client.get("/faults/active", headers=fault_headers).json() == []


def test_revert_unknown_run_is_404(client: TestClient, fault_headers: dict[str, str]) -> None:
    assert client.post(f"/faults/{uuid4()}/revert", headers=fault_headers).status_code == 404


def test_unknown_fault_type_is_rejected(client: TestClient, fault_headers: dict[str, str]) -> None:
    assert client.post("/faults/cpu_hog/inject", headers=fault_headers, json={}).status_code == 422


@pytest.mark.parametrize("params", [{"limit": 40}, {"unknown": 1}])
def test_invalid_variant_params_are_rejected(
    client: TestClient, fault_headers: dict[str, str], params: dict[str, int]
) -> None:
    response = client.post(
        "/faults/api_concurrency_limit_too_low/inject",
        headers=fault_headers,
        json={"params": params},
    )
    assert response.status_code == 422
    assert client.get("/faults/active", headers=fault_headers).json() == []


def test_inject_response_carries_the_ground_truth(
    client: TestClient, fault_headers: dict[str, str]
) -> None:
    run = client.post(
        "/faults/worker_paused/inject", headers=fault_headers, json={"seed": 1}
    ).json()
    assert run["status"] == "active"
    assert run["expected_proposal"] == {
        "action": "set_worker_concurrency",
        "params": {"concurrency": 2},
    }


@pytest.mark.parametrize(("fault_key", "ops_key"), [("same", "same"), ("", "ops"), ("fault", "")])
def test_settings_require_two_different_keys(fault_key: str, ops_key: str) -> None:
    with pytest.raises(ValidationError):
        Settings(
            fault_controller_api_key=SecretStr(fault_key), sandbox_ops_api_key=SecretStr(ops_key)
        )

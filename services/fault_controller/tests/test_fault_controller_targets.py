"""Docker and FX stub clients against mocked HTTP transports."""

import json

import httpx
import pytest

from fault_controller.targets import ContainerNotFoundError, DockerApi, FxStubControl


def _docker(
    containers: list[dict[str, str]], action_status: int = 204
) -> tuple[DockerApi, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/containers/json":
            return httpx.Response(200, json=containers)
        return httpx.Response(action_status)

    return DockerApi("unused", "incidentpilot", transport=httpx.MockTransport(handle)), requests


def test_docker_finds_the_container_by_compose_labels() -> None:
    docker, requests = _docker([{"Id": "abc123"}])
    docker.stop("demo-api")
    labels = json.loads(requests[0].url.params["filters"])["label"]
    assert labels == [
        "com.docker.compose.project=incidentpilot",
        "com.docker.compose.service=demo-api",
    ]
    assert requests[1].method == "POST"
    assert requests[1].url.path == "/containers/abc123/stop"


def test_docker_accepts_already_in_state() -> None:
    docker, _ = _docker([{"Id": "abc123"}], action_status=304)
    docker.start("demo-api")


def test_docker_raises_on_failure() -> None:
    docker, _ = _docker([{"Id": "abc123"}], action_status=500)
    with pytest.raises(httpx.HTTPStatusError):
        docker.restart("demo-api")


def test_docker_refuses_when_the_container_is_missing() -> None:
    docker, requests = _docker([])
    with pytest.raises(ContainerNotFoundError):
        docker.restart("demo-api")
    assert len(requests) == 1


def test_fx_control_reads_and_writes_with_the_key() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"delay_seconds": 0, "error_rate": 0.25})

    fx = FxStubControl("http://fx", "secret", transport=httpx.MockTransport(handle))
    assert fx.read() == {"delay_seconds": 0.0, "error_rate": 0.25}
    fx.write(4.5, 0.25)
    assert json.loads(seen[1].content) == {"delay_seconds": 4.5, "error_rate": 0.25}
    assert all(request.headers["X-Control-Key"] == "secret" for request in seen)

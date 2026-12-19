"""HTTP API: fault and noise endpoints (fault key) and the narrow restart endpoint (ops key)."""

import secrets
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Annotated, cast
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, ValidationError

from fault_controller.controller import (
    AutoReverter,
    FaultConflictError,
    FaultController,
    InjectRequest,
    RunNotFoundError,
)
from fault_controller.faults import FaultType
from fault_controller.ground_truth import FaultRun, create_store
from fault_controller.noise import NoiseGenerator, NoiseStatus
from fault_controller.settings import Settings
from fault_controller.targets import (
    ContainerControl,
    DemoApiTraffic,
    DemoDatabase,
    DockerApi,
    FxStubControl,
    SessionLock,
    Targets,
)

# Remediation may restart only these, by catalog name -> Compose service.
RESTARTABLE_SERVICES = {"api": "demo-api", "worker": "demo-worker"}


class NoiseStart(BaseModel):
    seed: int | None = Field(default=None, ge=0, lt=2**63)


class RestartOut(BaseModel):
    service: str
    restarted: bool


def _key_check(read_key: Callable[[Settings], str]) -> Callable[..., None]:
    def check(request: Request, x_api_key: Annotated[str | None, Header()] = None) -> None:
        expected = read_key(cast(Settings, request.app.state.settings))
        if x_api_key is None or not secrets.compare_digest(x_api_key, expected):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid API key")

    return check


require_fault_key = _key_check(lambda s: s.fault_controller_api_key.get_secret_value())
require_ops_key = _key_check(lambda s: s.sandbox_ops_api_key.get_secret_value())


def _controller(request: Request) -> FaultController:
    return cast(FaultController, request.app.state.controller)


def _noise(request: Request) -> NoiseGenerator:
    return cast(NoiseGenerator, request.app.state.noise)


ControllerDep = Annotated[FaultController, Depends(_controller)]
NoiseDep = Annotated[NoiseGenerator, Depends(_noise)]

faults_router = APIRouter(prefix="/faults", dependencies=[Depends(require_fault_key)])
noise_router = APIRouter(prefix="/noise", dependencies=[Depends(require_fault_key)])
ops_router = APIRouter(prefix="/ops", dependencies=[Depends(require_ops_key)])


@faults_router.post("/{fault_type}/inject")
def inject(
    fault_type: FaultType, body: InjectRequest, controller: ControllerDep, response: Response
) -> FaultRun:
    try:
        run, created = controller.inject(fault_type, body)
    except ValidationError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, exc.errors(include_url=False)
        ) from exc
    except FaultConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return run


@faults_router.post("/{run_id}/revert")
def revert(run_id: UUID, controller: ControllerDep) -> FaultRun:
    try:
        return controller.revert(run_id)
    except RunNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc


@faults_router.get("/active")
def active(controller: ControllerDep) -> list[FaultRun]:
    return controller.active()


@noise_router.post("/start")
def start_noise(body: NoiseStart, noise: NoiseDep) -> NoiseStatus:
    return noise.start(body.seed)


@noise_router.post("/stop")
def stop_noise(noise: NoiseDep) -> NoiseStatus:
    return noise.stop()


@noise_router.get("")
def noise_status(noise: NoiseDep) -> NoiseStatus:
    return noise.status()


@ops_router.post("/restart/{service}")
def restart_service(service: str, request: Request) -> RestartOut:
    if service not in RESTARTABLE_SERVICES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"service {service} may not be restarted")
    docker = cast(ContainerControl, request.app.state.docker)
    docker.restart(RESTARTABLE_SERVICES[service])
    return RestartOut(service=service, restarted=True)


def build_targets(settings: Settings) -> Targets:
    return Targets(
        docker=DockerApi(settings.docker_socket, settings.compose_project),
        fx=FxStubControl(settings.fx_base_url, settings.fx_stub_control_key.get_secret_value()),
        demo_db=DemoDatabase(settings),
        lock=SessionLock(settings),
        traffic=DemoApiTraffic(settings.demo_api_url),
        healthy_concurrency_limit=settings.max_in_flight_requests,
        healthy_worker_concurrency=settings.worker_concurrency,
    )


def create_app(settings: Settings, controller: FaultController | None = None) -> FastAPI:
    if controller is None:
        controller = FaultController(
            create_store(settings), build_targets(settings), settings.fault_auto_revert_seconds
        )

    noise = NoiseGenerator(
        controller.targets, settings.noise_min_interval_seconds, settings.noise_max_interval_seconds
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        controller.revert_all_active()
        reverter = AutoReverter(controller, settings.auto_revert_check_seconds)
        reverter.start()
        yield
        noise.stop()
        reverter.stop()

    app = FastAPI(title="Fault controller", lifespan=lifespan)
    app.state.settings = settings
    app.state.controller = controller
    app.state.docker = controller.targets.docker
    app.state.noise = noise
    app.include_router(faults_router)
    app.include_router(noise_router)
    app.include_router(ops_router)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return app

"""Inject and revert faults, record each run as ground truth, auto-revert runs that time out."""

import logging
import secrets
import threading
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, Field

from fault_controller.faults import FAULTS, FaultType
from fault_controller.ground_truth import FaultRun, RunStatus, RunStore
from fault_controller.targets import Targets

logger = logging.getLogger(__name__)


class InjectRequest(BaseModel):
    seed: int | None = Field(default=None, ge=0, lt=2**63)
    params: dict[str, Any] | None = None
    noise_seed: int | None = Field(default=None, ge=0, lt=2**63)


class FaultConflictError(Exception):
    pass


class RunNotFoundError(Exception):
    pass


class FaultController:
    """One fault at a time. A lock serialises API calls and the auto-revert loop."""

    def __init__(self, store: RunStore, targets: Targets, auto_revert_seconds: float) -> None:
        self._store = store
        self.targets = targets
        self._auto_revert = timedelta(seconds=auto_revert_seconds)
        self._lock = threading.Lock()

    def inject(self, fault_type: FaultType, request: InjectRequest) -> tuple[FaultRun, bool]:
        """Start a fault. Returns the run and whether it was created; an active run of the same
        fault is returned unchanged."""
        with self._lock:
            for active in self._store.active():
                if active.fault_type == fault_type:
                    return active, False
                raise FaultConflictError(f"another fault is active (run {active.run_id})")
            fault = FAULTS[fault_type]
            seed = request.seed if request.seed is not None else secrets.randbits(63)
            params = fault.params(seed, request.params)
            expected = fault.expected(params, self.targets)
            now = datetime.now(UTC)
            run = FaultRun(
                run_id=uuid4(),
                fault_type=fault_type,
                seed=seed,
                params=params,
                noise_seed=request.noise_seed,
                previous=fault.capture(self.targets),
                started_at=now,
                ended_at=None,
                expires_at=now + self._auto_revert,
                expected_root_cause=expected.root_cause,
                expected_proposal=expected.proposal,
                status=RunStatus.ACTIVE,
            )
            # Record first, so a crash mid-inject leaves an active run that startup cleanup reverts.
            self._store.insert(run)
            try:
                fault.apply(self.targets, params)
            except Exception:
                logger.exception("inject failed; reverting", extra={"fields": _fields(run)})
                fault.restore(self.targets, run.previous)
                self._store.finish(run.run_id, RunStatus.REVERTED, datetime.now(UTC))
                raise
            logger.info("fault injected", extra={"fields": {**_fields(run), "params": params}})
            return run, True

    def revert(self, run_id: UUID, status: RunStatus = RunStatus.REVERTED) -> FaultRun:
        """Undo a run. A finished run is returned unchanged."""
        with self._lock:
            run = self._store.get(run_id)
            if run is None:
                raise RunNotFoundError(f"no run {run_id}")
            if run.status != RunStatus.ACTIVE:
                return run
            FAULTS[run.fault_type].restore(self.targets, run.previous)
            finished = self._store.finish(run_id, status, datetime.now(UTC))
            logger.info("fault reverted", extra={"fields": {**_fields(run), "status": status}})
            return finished

    def active(self) -> list[FaultRun]:
        return self._store.active()

    def revert_expired(self) -> list[FaultRun]:
        expired = self._store.expired(datetime.now(UTC))
        return [self.revert(run.run_id, RunStatus.AUTO_REVERTED) for run in expired]

    def revert_all_active(self) -> list[FaultRun]:
        """At startup every active run is stale: the process that owned it has gone."""
        return [self.revert(run.run_id, RunStatus.AUTO_REVERTED) for run in self._store.active()]


class AutoReverter:
    """Background thread that reverts runs past their timeout."""

    def __init__(self, controller: FaultController, interval_seconds: float) -> None:
        self._controller = controller
        self._interval = interval_seconds
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="auto-revert", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=self._interval + 5)

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                self._controller.revert_expired()
            except Exception:
                # Keep the loop alive; the next tick retries.
                logger.exception("auto-revert failed")


def _fields(run: FaultRun) -> dict[str, str]:
    return {"run_id": str(run.run_id), "fault_type": run.fault_type}

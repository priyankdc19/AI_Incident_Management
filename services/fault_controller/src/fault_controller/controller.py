"""Inject and revert faults, record each run as ground truth, auto-revert runs that time out."""

import logging
import random
import secrets
import threading
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, Field

from fault_controller.faults import CONFIG_AUTHOR, FAULTS, Fault, FaultType
from fault_controller.ground_truth import FaultRun, RunStatus, RunStore
from fault_controller.noise_text import DECOY_CHANGES
from fault_controller.targets import Targets

logger = logging.getLogger(__name__)


class InjectRequest(BaseModel):
    seed: int | None = Field(default=None, ge=0, lt=2**63)
    params: dict[str, Any] | None = None
    noise_seed: int | None = Field(default=None, ge=0, lt=2**63)
    # Override the seeded choice of writing the fault's own change event / an earlier decoy.
    own_change_event: bool | None = None
    decoy: bool | None = None


# Share of runs that record their own (neutrally worded) change event, if the fault has one, and
# share of runs preceded by a decoy change.
OWN_CHANGE_SHARE = 0.6
DECOY_SHARE = 0.3
DECOY_MINUTES_BEFORE = (1.0, 5.0)


def draw_changes(seed: int) -> tuple[bool, bool, tuple[str, str, str], float]:
    """Seeded choice of (own change event, decoy, which decoy, minutes before the fault)."""
    rng = random.Random(f"{seed}:changes")  # noqa: S311 - reproducible runs, not security
    own = rng.random() < OWN_CHANGE_SHARE
    decoy = rng.random() < DECOY_SHARE
    return own, decoy, rng.choice(DECOY_CHANGES), round(rng.uniform(*DECOY_MINUTES_BEFORE), 1)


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
            captured = fault.capture(self.targets)
            expected = fault.expected(params, self.targets, captured)
            now = datetime.now(UTC)
            run = FaultRun(
                run_id=uuid4(),
                fault_type=fault_type,
                seed=seed,
                params=params,
                noise_seed=request.noise_seed,
                previous=captured,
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
                undo = fault.apply(self.targets, params) or {}
            except Exception:
                logger.exception("inject failed; reverting", extra={"fields": _fields(run)})
                fault.restore(self.targets, run.previous)
                self._store.finish(run.run_id, RunStatus.REVERTED, datetime.now(UTC))
                raise
            previous = {**run.previous, **undo}
            context = self._write_changes(fault, seed, request, now)
            expected = fault.expected(params, self.targets, previous)
            run = run.model_copy(
                update={
                    "previous": previous,
                    "context": context,
                    "expected_root_cause": expected.root_cause,
                    "expected_proposal": expected.proposal,
                }
            )
            self._store.update(
                run.run_id,
                previous=previous,
                context=context,
                expected_root_cause=expected.root_cause,
                expected_proposal=expected.proposal.model_dump(),
            )
            logger.info("fault injected", extra={"fields": {**_fields(run), "params": params}})
            return run, True

    def _write_changes(
        self, fault: Fault, seed: int, request: InjectRequest, now: datetime
    ) -> dict[str, Any]:
        """Write the run's change events: sometimes its own, sometimes an earlier decoy."""
        own, decoy, decoy_change, minutes_before = draw_changes(seed)
        if request.own_change_event is not None:
            own = request.own_change_event
        if request.decoy is not None:
            decoy = request.decoy
        context: dict[str, Any] = {"own_change_event": None, "decoy": None}
        if decoy:
            kind, description, actor = decoy_change
            occurred_at = now - timedelta(minutes=minutes_before)
            self.targets.demo_db.record_change(kind, description, actor, occurred_at)
            context["decoy"] = {
                "kind": kind,
                "description": description,
                "actor": actor,
                "minutes_before": minutes_before,
            }
        if own and fault.own_change is not None:
            kind, description = fault.own_change
            self.targets.demo_db.record_change(kind, description, CONFIG_AUTHOR, now)
            context["own_change_event"] = {"kind": kind, "description": description}
        return context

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

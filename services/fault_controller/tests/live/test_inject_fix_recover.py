"""Label validation by experiment (SPEC 5.4): every fault is proven against the running stack.

For each fault: inject and wait for its alert; apply the controller's expected proposal and require
recovery; inject again, apply the tempting wrong fix and require that the symptom stays. For the two
faults whose right answer is to not act, require that waiting resolves the spike and that no action
repairs bad data. A scenario that fails is retried once (Docker Desktop timing varies).
"""

import time
from dataclasses import dataclass
from typing import Any

import pytest
from live_stack import Stack, log

from fault_controller.faults import FaultType

pytestmark = pytest.mark.live

SEED = 2303
FIRE_DEADLINE = 600  # one full cycle of the variable load
RECOVER_DEADLINE = 420  # the data alert looks back 5 minutes
CLEAR_DEADLINE = 600
WRONG_GRACE = 60  # let a restart finish before judging
WRONG_WINDOW = 180
POLL = 5
HEALTHY_POOL = {"pool_size": 10}


@dataclass(frozen=True)
class Check:
    alerts: frozenset[str]
    wrong: tuple[str, dict[str, Any]] | None


ERRORS = frozenset({"ApiHighErrorRate"})
ERRORS_OR_LATENCY = frozenset({"ApiHighErrorRate", "ApiHighLatency"})
BIGGER_POOL = ("set_db_pool_size", {"pool_size": 20})
RESTART_API = ("restart_service", {"service": "api"})
RESTART_WORKER = ("restart_service", {"service": "worker"})

CHECKS: dict[FaultType, Check] = {
    FaultType.API_DOWN: Check(frozenset({"ApiUnavailable"}), None),
    FaultType.API_CONCURRENCY_LIMIT_TOO_LOW: Check(ERRORS, BIGGER_POOL),
    FaultType.DB_CONNECTION_LEAK: Check(ERRORS_OR_LATENCY, ("set_db_pool_size", {"pool_size": 50})),
    FaultType.MISSING_INDEX: Check(ERRORS_OR_LATENCY, BIGGER_POOL),
    FaultType.LOCK_CONTENTION: Check(ERRORS_OR_LATENCY, RESTART_API),
    FaultType.FX_PROVIDER_SLOW: Check(ERRORS_OR_LATENCY, BIGGER_POOL),
    FaultType.FX_PROVIDER_ERRORS: Check(ERRORS, RESTART_API),
    FaultType.BAD_FEATURE_FLAG: Check(ERRORS, RESTART_API),
    FaultType.WORKER_BAD_CONFIG: Check(frozenset({"JobFailureRate"}), RESTART_WORKER),
    FaultType.WORKER_PAUSED: Check(frozenset({"JobBacklogGrowing"}), RESTART_WORKER),
    FaultType.BAD_INPUT_BATCH: Check(frozenset({"ReconciliationMismatch"}), RESTART_WORKER),
    FaultType.TRANSIENT_SPIKE: Check(ERRORS_OR_LATENCY, BIGGER_POOL),
}


class CheckFailedError(AssertionError):
    pass


def _wait_clear(stack: Stack, deadline: float) -> float:
    start = time.monotonic()
    while time.monotonic() - start < deadline:
        if not stack.alerts():
            return time.monotonic() - start
        time.sleep(POLL)
    raise CheckFailedError(f"alerts did not clear within {deadline:.0f} s: {stack.alerts()}")


def _wait_fired(stack: Stack, alerts: frozenset[str]) -> tuple[str, float]:
    start = time.monotonic()
    while time.monotonic() - start < FIRE_DEADLINE:
        firing = [name for name, state in stack.alerts().items() if state == "firing"]
        if fired := next((name for name in firing if name in alerts), None):
            return fired, time.monotonic() - start
        time.sleep(POLL)
    raise CheckFailedError(f"none of {sorted(alerts)} fired within {FIRE_DEADLINE} s")


def _symptom_stays(stack: Stack, alerts: frozenset[str]) -> bool:
    time.sleep(WRONG_GRACE)
    start = time.monotonic()
    while time.monotonic() - start < WRONG_WINDOW:
        if any(stack.alerts().get(name) == "firing" for name in alerts):
            return True
        time.sleep(POLL)
    return False


def _cleanup(stack: Stack, run: dict[str, Any], action: str) -> None:
    stack.revert(run["run_id"])
    if action == "set_db_pool_size":
        stack.act("set_db_pool_size", HEALTHY_POOL)


def _variant(run: dict[str, Any]) -> str:
    return ", ".join(f"{key}={value}" for key, value in run["params"].items()) or "-"


def _proposal(proposal: dict[str, Any]) -> str:
    params = ", ".join(f"{key}={value}" for key, value in proposal["params"].items())
    return f"`{proposal['action']}({params})`"


def _run_standard(stack: Stack, fault: FaultType, check: Check) -> dict[str, Any]:
    _wait_clear(stack, CLEAR_DEADLINE)
    run = stack.inject(fault, SEED)
    log(f"{fault}: injected {_variant(run)}")
    fired, fired_after = _wait_fired(stack, check.alerts)
    log(f"{fault}: {fired} firing after {fired_after:.0f} s")
    proposal = run["expected_proposal"]
    stack.act(proposal["action"], proposal["params"])
    try:
        recovered_after = _wait_clear(stack, RECOVER_DEADLINE)
    finally:
        stack.revert(run["run_id"])
    log(f"{fault}: recovered {recovered_after:.0f} s after the correct fix")
    row = {
        "fault": f"`{fault}`",
        "variant": _variant(run),
        "alert": fired,
        "fired_after": f"{fired_after:.0f} s",
        "correct_fix": _proposal(proposal),
        "recovered_after": f"{recovered_after:.0f} s",
    }
    if check.wrong is None:
        return {**row, "wrong_fix": "none", "wrong_outcome": "-"}
    _wait_clear(stack, CLEAR_DEADLINE)
    run = stack.inject(fault, SEED)
    _wait_fired(stack, check.alerts)
    action, params = check.wrong
    stack.act(action, params)
    try:
        stays = _symptom_stays(stack, check.alerts)
    finally:
        _cleanup(stack, run, action)
    log(f"{fault}: after wrong fix {action}, symptom stays: {stays}")
    if not stays:
        raise CheckFailedError(f"the wrong fix {action} also recovered {fault}")
    wrong = {"action": action, "params": params}
    return {**row, "wrong_fix": _proposal(wrong), "wrong_outcome": "symptom stays"}


def _run_spike(stack: Stack, fault: FaultType, check: Check) -> dict[str, Any]:
    """The spike must clear by itself, and acting must not change that."""
    cleared: list[float] = []
    for action in (None, check.wrong):
        _wait_clear(stack, CLEAR_DEADLINE)
        run = stack.inject(fault, SEED)
        fired, fired_after = _wait_fired(stack, check.alerts)
        if action:
            stack.act(*action)
        try:
            cleared.append(_wait_clear(stack, RECOVER_DEADLINE))
        finally:
            _cleanup(stack, run, action[0] if action else "")
        log(f"{fault}: cleared {cleared[-1]:.0f} s after firing (action: {action})")
    return {
        "fault": f"`{fault}`",
        "variant": _variant(run),
        "alert": fired,
        "fired_after": f"{fired_after:.0f} s",
        "correct_fix": _proposal(run["expected_proposal"]),
        "recovered_after": f"{cleared[0]:.0f} s, on its own",
        "wrong_fix": _proposal({"action": check.wrong[0], "params": check.wrong[1]})
        if check.wrong
        else "-",
        "wrong_outcome": f"no change: cleared after {cleared[1]:.0f} s",
    }


def _run_bad_input(stack: Stack, fault: FaultType, check: Check) -> dict[str, Any]:
    """Waiting clears the alert but leaves the rows; no catalog action repairs them either."""
    row = _run_standard_without_wrong(stack, fault, check)
    _wait_clear(stack, CLEAR_DEADLINE)
    run = stack.inject(fault, SEED)
    _wait_fired(stack, check.alerts)
    ids = run["previous"]["inserted_ids"]
    assert check.wrong is not None
    stack.act(*check.wrong)
    time.sleep(WRONG_GRACE)
    remaining = stack.rows_present(ids)
    stack.revert(run["run_id"])
    log(f"{fault}: after {check.wrong[0]}, {remaining} of {len(ids)} rows remain")
    if remaining != len(ids):
        raise CheckFailedError(f"{check.wrong[0]} changed the ledger rows")
    return {
        **row,
        "wrong_fix": _proposal({"action": check.wrong[0], "params": check.wrong[1]}),
        "wrong_outcome": f"no change: {remaining} of {len(ids)} rows remain",
    }


def _run_standard_without_wrong(stack: Stack, fault: FaultType, check: Check) -> dict[str, Any]:
    return _run_standard(stack, fault, Check(check.alerts, None))


@pytest.mark.parametrize("fault", list(CHECKS), ids=str)
def test_inject_fix_recover(stack: Stack, results: list[dict[str, Any]], fault: FaultType) -> None:
    check = CHECKS[fault]
    scenario = {
        FaultType.TRANSIENT_SPIKE: _run_spike,
        FaultType.BAD_INPUT_BATCH: _run_bad_input,
    }.get(fault, _run_standard)
    for attempt in (1, 2):
        try:
            row = scenario(stack, fault, check)
        except CheckFailedError as failure:
            log(f"{fault}: attempt {attempt} failed: {failure}")
            for active in stack.active_runs():
                stack.revert(active["run_id"])
            if attempt == 2:
                results.append({"fault": f"`{fault}`", "attempts": 2, "result": f"FAIL: {failure}"})
                raise
            continue
        results.append({**row, "attempts": attempt, "result": "pass"})
        return

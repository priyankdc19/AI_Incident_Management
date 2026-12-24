"""Phase 5 closing check: every live fault, end to end through Alertmanager and the API.

For each of the 12 faults: wait until the stack is healthy and the API is idle, inject the fault,
wait for the incident Alertmanager opens, wait for the workflow to finish, revert. An incident
passes when its diagnosis cites evidence that exists, lists ruled-out causes, and a catalog proposal
follows.
Accuracy is Phase 7's job; the controller's expected action is shown for information only and never
reaches IncidentPilot.

    uv run python scripts/phase5_closing_check.py      (about 1 h, about $0.15 of model calls)
    uv run python scripts/phase5_closing_check.py bad_feature_flag     (re-run some faults only)

Starts the background load and the API itself, with long-term memory writes off.
Writes docs/phase5_closing_results.md; a re-run replaces only its faults' rows.
"""

import argparse
import os
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from incident_catalog import ACTIONS
from live_stack import ROOT, Stack, log, read_env

from fault_controller.faults import FaultType

SEED = 2303
LOAD_ARGS = ["--mode", "variable", "--rate", "100", "--seed", str(SEED)]
API_URL = "http://127.0.0.1:8000"
RESULTS_FILE = ROOT / "docs" / "phase5_closing_results.md"
FIRE_DEADLINE = 600
RUN_DEADLINE = 900
CLEAR_DEADLINE = 600
POLL = 5


class CheckFailedError(AssertionError):
    pass


def _wait(what: str, deadline: float, ready: Any) -> Any:
    start = time.monotonic()
    while time.monotonic() - start < deadline:
        if value := ready():
            return value
        time.sleep(POLL)
    raise CheckFailedError(f"{what} not within {deadline:.0f} s")


def _incidents(api: httpx.Client) -> list[dict[str, Any]]:
    return list(api.get("/incidents").raise_for_status().json())


def _idle(api: httpx.Client, since: datetime) -> bool:
    """No incident opened during this check is still queued or running."""
    mine = [i for i in _incidents(api) if datetime.fromisoformat(i["received_at"]) >= since]
    return all(i["status"] in ("done", "failed") for i in mine)


def _first_since(api: httpx.Client, since: datetime) -> dict[str, Any] | None:
    new = [i for i in _incidents(api) if datetime.fromisoformat(i["received_at"]) >= since]
    return min(new, key=lambda i: i["received_at"]) if new else None


def _finished(api: httpx.Client, incident_id: str) -> dict[str, Any] | None:
    detail: dict[str, Any] = api.get(f"/incidents/{incident_id}").raise_for_status().json()
    return detail if detail["incident"]["status"] in ("done", "failed") else None


def _problems(state: dict[str, Any] | None) -> list[str]:
    if state is None:
        return ["no saved state"]
    diagnosis, proposal = state.get("diagnosis"), state.get("proposal")
    if diagnosis is None:
        return [f"no diagnosis ({state.get('escalation_reason')})"]
    problems = []
    ids = {e["id"] for e in state["evidence"]}
    cited = {i for f in diagnosis["confirmed_facts"] for i in f["evidence_ids"]}
    if not cited or not cited <= ids:
        problems.append("diagnosis does not cite existing evidence")
    if not diagnosis["ruled_out"]:
        problems.append("no ruled-out causes")
    if proposal is None:
        problems.append(f"no proposal ({state.get('escalation_reason')})")
    elif proposal["action"] not in ACTIONS:
        problems.append(f"proposal {proposal['action']} is not in the catalog")
    return problems


def _check(stack: Stack, api: httpx.Client, fault: FaultType, began: datetime) -> dict[str, Any]:
    _wait("healthy stack", CLEAR_DEADLINE, lambda: not stack.alerts())
    _wait("idle API", RUN_DEADLINE, lambda: _idle(api, began))
    since = datetime.now(UTC)
    run = stack.inject(fault, SEED)
    log(f"{fault}: injected")
    try:
        incident = _wait("an incident", FIRE_DEADLINE, lambda: _first_since(api, since))
        log(f"{fault}: incident {incident['incident_id']} for {incident['alert']}")
        detail = _wait(
            "the workflow", RUN_DEADLINE, lambda: _finished(api, incident["incident_id"])
        )
    finally:
        stack.revert(run["run_id"])
    state = detail["state"]
    problems = _problems(state)
    if detail["incident"]["status"] == "failed":
        problems.insert(0, f"run failed: {detail['incident']['error']}")
    diagnosis, proposal = (state or {}).get("diagnosis"), (state or {}).get("proposal")
    row = {
        "fault": f"`{fault}`",
        "run": f"{datetime.fromisoformat(incident['received_at']):%Y-%m-%d %H:%M}",
        "alert": incident["alert"],
        "incident": f"`{incident['incident_id']}`",
        "evidence": len((state or {}).get("evidence", [])),
        "rounds": (state or {}).get("investigation_rounds", "-"),
        "confidence": f"{diagnosis['confidence']:.2f}" if diagnosis else "-",
        "proposal": f"`{proposal['action']}`" if proposal else "-",
        "expected": f"`{run['expected_proposal']['action']}`",
        "outcome": (state or {}).get("outcome") or "-",
        "cost": f"${sum(c['cost_usd'] for c in (state or {}).get('llm_calls', [])):.4f}",
        "result": "pass" if not problems else "FAIL: " + "; ".join(problems),
    }
    log(f"{fault}: {row['proposal']} confidence {row['confidence']} -> {row['result']}")
    return row


COLUMNS = [
    "fault",
    "run",
    "alert",
    "incident",
    "evidence",
    "rounds",
    "confidence",
    "proposal",
    "expected",
    "outcome",
    "cost",
    "result",
]


def _read() -> dict[str, dict[str, str]]:
    """Rows of an earlier run, by fault, so a re-run keeps the faults it does not repeat."""
    if not RESULTS_FILE.exists():
        return {}
    rows = {}
    for line in RESULTS_FILE.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip("|").split("|")]
        if line.startswith("| `") and len(cells) == len(COLUMNS):
            row = dict(zip(COLUMNS, cells, strict=True))
            rows[row["fault"]] = row
    return rows


def _write(rows: dict[str, dict[str, Any]]) -> None:
    ordered = [rows[f"`{f}`"] for f in FaultType if f"`{f}`" in rows]
    passed = sum(r["result"] == "pass" for r in ordered)
    lines = [
        "# Phase 5 closing check results",
        "",
        "Generated by `scripts/phase5_closing_check.py` (`run`: when the incident opened, UTC),",
        f"under `scripts/load.py {' '.join(LOAD_ARGS)}`. Do not edit by hand.",
        f"{passed} of {len(ordered)} pass.",
        "",
        "Pass = the diagnosis cites existing evidence, lists ruled-out causes, and a catalog",
        "proposal follows. `expected` is the fault controller's answer, shown for information:",
        "accuracy is measured in Phase 7. Until Phase 6 adds approvals, no change is executed,",
        "so changes end `escalated`.",
        "",
        "| " + " | ".join(COLUMNS) + " |",
        "|" + "---|" * len(COLUMNS),
    ]
    lines += ["| " + " | ".join(str(r.get(c, "-")) for c in COLUMNS) + " |" for r in ordered]
    RESULTS_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("faults", nargs="*", type=FaultType, help="default: all 12")
    faults: list[FaultType] = parser.parse_args().faults or list(FaultType)
    stack = Stack(read_env(ROOT / ".env"))
    if stack.active_runs():
        raise SystemExit("a fault is already active; revert it first")
    logs = Path(tempfile.mkdtemp(prefix="closing-check-"))
    log(f"logs in {logs}")
    env = {**os.environ, "LONG_TERM_MEMORY_WRITES": "false", "PYTHONIOENCODING": "utf-8"}
    with (logs / "api.log").open("w") as api_log, (logs / "load.log").open("w") as load_log:
        server = subprocess.Popen(
            [sys.executable, "-m", "incidentpilot.api"], stdout=api_log, stderr=api_log, env=env
        )
        load = subprocess.Popen(  # noqa: S603 - our own script with fixed arguments
            [sys.executable, str(ROOT / "scripts" / "load.py"), *LOAD_ARGS],
            stdout=load_log,
            stderr=subprocess.STDOUT,
        )
        rows: dict[str, dict[str, Any]] = {**(_read() if faults != list(FaultType) else {})}
        started = datetime.now(UTC)
        try:
            # a new connection per request: polling every 5 s races the server's 5 s keep-alive
            no_reuse = httpx.Limits(max_keepalive_connections=0)
            api = httpx.Client(base_url=API_URL, timeout=30, limits=no_reuse)
            _wait("the API", 60, lambda: _reachable(api))
            time.sleep(60)  # let rates and alert windows settle
            for fault in faults:
                key = f"`{fault}`"
                try:
                    rows[key] = _check(stack, api, fault, started)
                except CheckFailedError as failure:
                    log(f"{fault}: {failure}")
                    rows[key] = {"fault": key, "result": f"FAIL: {failure}"}
                _write(rows)
        finally:
            for active in stack.active_runs():
                stack.revert(active["run_id"])
            load.terminate()
            server.terminate()
            load.wait(timeout=30)
            server.wait(timeout=30)
    passed = sum(rows[f"`{f}`"]["result"] == "pass" for f in faults)
    log(f"{passed} of {len(faults)} pass; see {RESULTS_FILE}")
    return 0 if passed == len(faults) else 1


def _reachable(api: httpx.Client) -> bool:
    try:
        api.get("/incidents")
    except httpx.TransportError:
        return False
    return True


if __name__ == "__main__":
    sys.exit(main())

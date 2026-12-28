"""Phase 6 live runs: faults end to end through Alertmanager, the API, a person's approval, the
remediation server and verification.

One fault per group must end `resolved` (fault -> diagnosis -> approval via the API -> fix ->
verification), `bad_input_batch` must end `escalated` and `transient_spike` `closed_no_action`.
One more run is paused by a person while it investigates, stays paused, and is resumed.

The script plays the approver. It approves a proposal only if it is the fault controller's expected
action, the way a person who knows the answer would, and rejects anything else (the incident is then
handed over and the run fails). The expected action is read by this script only; it never reaches
IncidentPilot.

    uv run python scripts/phase6_live_runs.py        (about 1 h, about $0.10 of model calls)
    uv run python scripts/phase6_live_runs.py worker_paused     (re-run some runs only)

Starts the background load and the API itself, with long-term memory writes off.
Writes docs/phase6_live_results.md; a re-run replaces only its runs' rows.
"""

import argparse
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from live_stack import ROOT, Stack, log, read_env
from psycopg import Connection

from incidentpilot.workflow.settings import WorkflowSettings

SEED = 2303
LOAD_ARGS = ["--mode", "variable", "--rate", "100", "--seed", str(SEED)]
API_URL = "http://127.0.0.1:8000"
RESULTS_FILE = ROOT / "docs" / "phase6_live_results.md"
APPROVER = "priyank"
FIRE_DEADLINE = 600
RUN_DEADLINE = 1200
CLEAR_DEADLINE = 600
HOLD_PAUSED_S = 60
POLL = 5
FINISHED = ("done", "failed")


@dataclass(frozen=True)
class Run:
    name: str
    fault: str
    group: str
    outcome: str
    pause: bool = False


RUNS = [
    Run("worker_paused", "worker_paused", "easy", "resolved"),
    Run("fx_provider_slow", "fx_provider_slow", "latency", "resolved"),
    Run("api_concurrency_limit_too_low", "api_concurrency_limit_too_low", "errors", "resolved"),
    Run("bad_input_batch", "bad_input_batch", "no-action", "escalated"),
    Run("transient_spike", "transient_spike", "no-action", "closed_no_action"),
    Run("pause_resume", "worker_bad_config", "easy", "resolved", pause=True),
]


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
    """No incident opened during these runs is still queued, running, paused or waiting."""
    mine = [i for i in _incidents(api) if datetime.fromisoformat(i["received_at"]) >= since]
    return all(i["status"] in FINISHED for i in mine)


def _first_since(api: httpx.Client, since: datetime) -> dict[str, Any] | None:
    new = [i for i in _incidents(api) if datetime.fromisoformat(i["received_at"]) >= since]
    return min(new, key=lambda i: i["received_at"]) if new else None


def _detail(api: httpx.Client, incident_id: str) -> dict[str, Any]:
    return dict(api.get(f"/incidents/{incident_id}").raise_for_status().json())


def _status(api: httpx.Client, incident_id: str) -> str:
    return str(_detail(api, incident_id)["incident"]["status"])


def _pending(api: httpx.Client, incident_id: str) -> dict[str, Any] | None:
    waiting = api.get("/approvals/pending").raise_for_status().json()
    return next((a for a in waiting if a["incident_id"] == incident_id), None)


def _next_stop(api: httpx.Client, incident_id: str) -> dict[str, Any] | None:
    """The incident's detail once it is finished or waits for approval."""
    detail = _detail(api, incident_id)
    if detail["incident"]["status"] in FINISHED:
        return detail
    if detail["incident"]["status"] == "awaiting_approval" and _pending(api, incident_id):
        return detail
    return None


def _pause_and_resume(api: httpx.Client, incident_id: str) -> str:
    """A person pauses the incident while it investigates, waits, then resumes it."""
    _wait("the incident running", RUN_DEADLINE, lambda: _status(api, incident_id) == "running")
    body = {"by": APPROVER, "reason": "checking the worker by hand first"}
    api.post(f"/incidents/{incident_id}/pause", json=body).raise_for_status()
    log(f"{incident_id}: pause requested")
    row = _wait(
        "the pause",
        RUN_DEADLINE,
        lambda: (r := _detail(api, incident_id)["incident"])["status"] == "paused" and r,
    )
    if row["pause_kind"] != "manual":
        raise CheckFailedError(f"paused as {row['pause_kind']}, not manual")
    steps = len((_detail(api, incident_id)["state"] or {}).get("timeline", []))
    time.sleep(HOLD_PAUSED_S)
    held = _detail(api, incident_id)
    now = len((held["state"] or {}).get("timeline", []))
    if held["incident"]["status"] != "paused" or now != steps:
        raise CheckFailedError("the incident moved while paused")
    api.post(f"/incidents/{incident_id}/resume", json={"by": APPROVER}).raise_for_status()
    log(f"{incident_id}: paused {HOLD_PAUSED_S} s after {steps} timeline entries, resumed")
    return f"paused after {steps} entries, held {HOLD_PAUSED_S} s, resumed"


def _decide(api: httpx.Client, incident_id: str, expected: dict[str, Any]) -> str:
    """Approve the proposal if it is the expected action, else reject it."""
    approval = _pending(api, incident_id)
    if approval is None:
        raise CheckFailedError("the approval disappeared")
    action, params = approval["action"], approval["params"]
    right = action == expected["action"]
    decision = "approve" if right else "reject"
    comment = "matches what I found" if right else f"I expected {expected['action']}"
    body = {"decision": decision, "by": APPROVER, "comment": comment}
    api.post(f"/approvals/{approval['approval_id']}", json=body).raise_for_status()
    done = "approved" if right else "rejected"
    log(f"{incident_id}: {done} {action} {params}")
    return done


def _audit(incident_id: str) -> dict[str, int]:
    """Counts from IncidentPilot's audit log: executions, pauses and resumes."""
    settings = WorkflowSettings()
    with Connection.connect(settings.conninfo()) as conn:
        rows = conn.execute(
            "SELECT action, outcome, tool FROM audit.events WHERE incident_id = %s",
            (incident_id,),
        ).fetchall()
    return {
        "executed": sum(
            1 for a, o, t in rows if a == "tool_call" and t == "execute_action" and o == "ok"
        ),
        "paused": sum(1 for a, o, _ in rows if a == "pause" and o == "paused"),
        "resumed": sum(1 for a, o, _ in rows if a == "resume" and o == "resumed"),
    }


def _executed(state: dict[str, Any]) -> list[str]:
    return [e["note"] for e in state["timeline"] if e["node"] == "execute"]


def _check(stack: Stack, api: httpx.Client, run: Run, began: datetime) -> dict[str, Any]:
    _wait("healthy stack", CLEAR_DEADLINE, lambda: not stack.alerts())
    _wait("idle API", RUN_DEADLINE, lambda: _idle(api, began))
    since = datetime.now(UTC)
    fault_run = stack.inject(run.fault, SEED)
    expected = fault_run["expected_proposal"]
    log(f"{run.name}: injected {run.fault}")
    decision, paused = "-", "-"
    try:
        incident = _wait("an incident", FIRE_DEADLINE, lambda: _first_since(api, since))
        incident_id = incident["incident_id"]
        log(f"{run.name}: incident {incident_id} for {incident['alert']}")
        if run.pause:
            paused = _pause_and_resume(api, incident_id)
        detail = _wait("the workflow", RUN_DEADLINE, lambda: _next_stop(api, incident_id))
        if detail["incident"]["status"] == "awaiting_approval":
            decision = _decide(api, incident_id, expected)
            detail = _wait(
                "the workflow",
                RUN_DEADLINE,
                lambda: (d := _detail(api, incident_id))["incident"]["status"] in FINISHED and d,
            )
    finally:
        stack.revert(fault_run["run_id"])
    state = detail["state"] or {}
    proposal, verification = state.get("proposal"), state.get("verification")
    outcome = state.get("outcome") or "-"
    audit = _audit(incident_id)
    problems = []
    if detail["incident"]["status"] == "failed":
        problems.append(f"run failed: {detail['incident']['error']}")
    if outcome != run.outcome:
        problems.append(f"ended {outcome}, expected {run.outcome}")
    if run.outcome == "resolved":
        if decision != "approved":
            problems.append(f"not approved ({decision})")
        if audit["executed"] != 1 or len(_executed(state)) != 1:
            problems.append(f"executed {audit['executed']} times")
        if not (verification and verification["recovered"]):
            problems.append("not verified as recovered")
    elif audit["executed"]:
        problems.append("an action was executed")
    if run.pause and (audit["paused"], audit["resumed"]) < (1, 1):
        problems.append(f"pause and resume not audited: {audit}")
    row = {
        "run": f"`{run.name}`",
        "group": run.group,
        "opened": f"{datetime.fromisoformat(incident['received_at']):%Y-%m-%d %H:%M}",
        "incident": f"`{incident_id}`",
        "proposal": f"`{proposal['action']}`" if proposal else "-",
        "expected": f"`{expected['action']}`",
        "approval": decision,
        "executed": audit["executed"],
        "verified": "recovered" if verification and verification["recovered"] else "-",
        "outcome": outcome,
        "pause": paused,
        "cost": f"${sum(c['cost_usd'] for c in state.get('llm_calls', [])):.4f}",
        "result": "pass" if not problems else "FAIL: " + "; ".join(problems),
    }
    log(f"{run.name}: {row['proposal']} {decision} -> {outcome}: {row['result']}")
    return row


COLUMNS = [
    "run",
    "group",
    "opened",
    "incident",
    "proposal",
    "expected",
    "approval",
    "executed",
    "verified",
    "outcome",
    "pause",
    "cost",
    "result",
]


def _read() -> dict[str, dict[str, str]]:
    """Rows of an earlier run, by run name, so a re-run keeps the runs it does not repeat."""
    if not RESULTS_FILE.exists():
        return {}
    rows = {}
    for line in RESULTS_FILE.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip("|").split("|")]
        if line.startswith("| `") and len(cells) == len(COLUMNS):
            row = dict(zip(COLUMNS, cells, strict=True))
            rows[row["run"]] = row
    return rows


def _write(rows: dict[str, dict[str, Any]]) -> None:
    ordered = [rows[f"`{r.name}`"] for r in RUNS if f"`{r.name}`" in rows]
    passed = sum(r["result"] == "pass" for r in ordered)
    lines = [
        "# Phase 6 live run results",
        "",
        "Generated by `scripts/phase6_live_runs.py` (`opened`: when the incident opened, UTC),",
        f"under `scripts/load.py {' '.join(LOAD_ARGS)}`. Do not edit by hand.",
        f"{passed} of {len(ordered)} pass.",
        "",
        "Each run goes through Alertmanager, the API, the approval endpoint, the remediation",
        f"server and verification. The approver (`{APPROVER}`, played by the script) approves only",
        "the fault controller's expected action and rejects anything else; `expected` is never",
        "shown to IncidentPilot. `executed` counts `execute_action` calls in the audit log.",
        f"`pause_resume` is paused by a person while it runs, held {HOLD_PAUSED_S} s, and resumed.",
        "",
        "| " + " | ".join(COLUMNS) + " |",
        "|" + "---|" * len(COLUMNS),
    ]
    lines += ["| " + " | ".join(str(r.get(c, "-")) for c in COLUMNS) + " |" for r in ordered]
    RESULTS_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _reachable(api: httpx.Client) -> bool:
    try:
        api.get("/incidents")
    except httpx.TransportError:
        return False
    return True


def main() -> int:
    parser = argparse.ArgumentParser()
    names = [r.name for r in RUNS]
    parser.add_argument("runs", nargs="*", choices=names, help="default: all")
    chosen = parser.parse_args().runs or names
    runs = [r for r in RUNS if r.name in chosen]
    stack = Stack(read_env(ROOT / ".env"))
    if stack.active_runs():
        raise SystemExit("a fault is already active; revert it first")
    logs = Path(tempfile.mkdtemp(prefix="phase6-runs-"))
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
        rows: dict[str, dict[str, Any]] = {**(_read() if len(runs) < len(RUNS) else {})}
        started = datetime.now(UTC)
        try:
            # a new connection per request: polling every 5 s races the server's 5 s keep-alive
            no_reuse = httpx.Limits(max_keepalive_connections=0)
            api = httpx.Client(base_url=API_URL, timeout=30, limits=no_reuse)
            _wait("the API", 60, lambda: _reachable(api))
            time.sleep(60)  # let rates and alert windows settle
            for run in runs:
                key = f"`{run.name}`"
                try:
                    rows[key] = _check(stack, api, run, started)
                except CheckFailedError as failure:
                    log(f"{run.name}: {failure}")
                    rows[key] = {"run": key, "group": run.group, "result": f"FAIL: {failure}"}
                _write(rows)
        finally:
            for active in stack.active_runs():
                stack.revert(active["run_id"])
            load.terminate()
            server.terminate()
            load.wait(timeout=30)
            server.wait(timeout=30)
    passed = sum(rows[f"`{r.name}`"]["result"] == "pass" for r in runs)
    log(f"{passed} of {len(runs)} pass; see {RESULTS_FILE}")
    return 0 if passed == len(runs) else 1


if __name__ == "__main__":
    sys.exit(main())

"""Records fault runs into replay bundles and labels (docs/DATASETS.md 2).

Usage: uv run python -m incident_datasets.campaign pilot|full [--limit N] [--quiet-minutes M]

Per plan row: wait for a healthy, quiet stack; restart noise with the row's seed; inject; wait for
the first webhook; record every source as of webhook + 60 s; revert; wait for alerts to clear; then
accept or discard. Every attempt goes to campaign.jsonl, so a stopped campaign resumes.
"""

import argparse
import gzip
import json
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import BaseModel

from fault_controller.faults import FaultType
from incident_datasets import checks
from incident_datasets.faults import FAULTS, HELD_OUT
from incident_datasets.plan import PlanRow, Split, full_plan, pilot_plan, read_plan, write_plan
from incident_datasets.sources import (
    CHANGES_WINDOW,
    DB_WINDOW,
    LOGS_WINDOW,
    METRICS_WINDOW,
    DbSampler,
    Stack,
    db_conninfo,
    iso,
    read_env,
)
from incident_datasets.webhook import WebhookReceiver, alert_name

ROOT = Path(__file__).resolve().parents[3]
OUTPUT = ROOT / "datasets" / "output"
SCHEMA_VERSION = 1
OBSERVE_AFTER = timedelta(seconds=60)
INGEST_LAG_S = 15  # let Prometheus and Loki take in the last seconds before reading the windows
READY_DEADLINE_S = 600
FIRE_DEADLINE_S = 600
CLEAR_DEADLINE_S = 420
POLL_S = 5
MAX_ATTEMPTS = 3
MAX_DISCARD_SHARE = 0.15
MIN_ATTEMPTS_FOR_SHARE = 8
LOAD_ARGS = ["--mode", "variable", "--rate", "100", "--seed", "3302"]
LOAD_WARMUP_S = 60


class Attempt(BaseModel):
    plan_row: int
    attempt: int
    fault_type: FaultType
    split: Split
    bundle_id: str
    accepted: bool
    reason: str | None
    detail: str | None
    alert: str | None
    fired_after_s: float | None
    recovered_after_s: float | None
    started_at: str
    seconds: float


class Label(BaseModel):
    schema_version: int
    bundle_id: str
    controller_run_id: str
    plan_row: int
    split: Split
    fault_type: FaultType
    group: str
    held_out: bool
    variant: dict[str, Any]
    seed: int
    noise_seed: int
    own_change_event: bool
    decoy: bool
    root_cause_code: str
    expected_root_cause: str
    expected_proposal: dict[str, Any]
    alert: str
    fired_after_s: float
    recovered_after_s: float
    injected_at: str
    observed_at: str


@dataclass(frozen=True)
class Paths:
    root: Path

    @property
    def bundles(self) -> Path:
        return self.root / "bundles"

    @property
    def discarded(self) -> Path:
        return self.root / "discarded"

    @property
    def labels(self) -> Path:
        return self.root / "labels" / "labels.jsonl"

    @property
    def plan(self) -> Path:
        return self.root / "labels" / "plan.jsonl"

    @property
    def attempts(self) -> Path:
        return self.root / "campaign.jsonl"

    @property
    def load_log(self) -> Path:
        return self.root / "load.log"


class Discard(Exception):  # noqa: N818 - a reason, not an error
    def __init__(self, reason: str, detail: str | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


class LoadGenerator:
    """The variable load for the whole campaign, and the times it reported a pause (standby)."""

    def __init__(self, log_path: Path) -> None:
        self._log_path = log_path
        self.pauses: list[datetime] = []
        self._process: subprocess.Popen[bytes] | None = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._watch, name="load-watch", daemon=True)

    def start(self) -> None:
        self._log_path.parent.mkdir(parents=True, exist_ok=True)
        output = self._log_path.open("a", encoding="utf-8")
        self._process = subprocess.Popen(  # noqa: S603 - our own script with fixed arguments
            [sys.executable, str(ROOT / "scripts" / "load.py"), *LOAD_ARGS],
            stdout=output,
            stderr=subprocess.STDOUT,
        )
        self._thread.start()

    def alive(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def stop(self) -> None:
        self._stop.set()
        if self._process is not None:
            self._process.terminate()
            self._process.wait(timeout=30)

    def _watch(self) -> None:
        with self._log_path.open(encoding="utf-8") as log:
            log.seek(0, 2)
            while not self._stop.is_set():
                for line in log.readlines():
                    if line.startswith("paused:"):
                        self.pauses.append(datetime.now(UTC))
                self._stop.wait(2)


def log(message: str) -> None:
    print(time.strftime("%H:%M:%S"), message, flush=True)


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=1), encoding="utf-8")


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    text = "".join(json.dumps(row) + "\n" for row in rows)
    if path.suffix == ".gz":
        path.write_bytes(gzip.compress(text.encode("utf-8")))
    else:
        path.write_text(text, encoding="utf-8")


def _append(path: Path, model: BaseModel) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as file:
        file.write(model.model_dump_json() + "\n")


def _commit() -> str:
    """HEAD, marked "-dirty" when the working tree has changes the commit does not hold."""
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"],  # noqa: S607 - git on PATH
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    changes = subprocess.run(
        ["git", "status", "--porcelain"],  # noqa: S607 - git on PATH
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    return head + ("-dirty" if changes else "")


def _wait(condition: Callable[[], bool], deadline_s: float) -> float | None:
    start = time.monotonic()
    while time.monotonic() - start < deadline_s:
        if condition():
            return time.monotonic() - start
        time.sleep(POLL_S)
    return None


def _sleep_until(moment: datetime) -> None:
    time.sleep(max(0.0, (moment - datetime.now(UTC)).total_seconds()))


class Campaign:
    def __init__(
        self,
        stack: Stack,
        sampler: DbSampler,
        webhook: WebhookReceiver,
        load: LoadGenerator,
        paths: Paths,
        quiet: timedelta,
    ) -> None:
        self._stack = stack
        self._sampler = sampler
        self._webhook = webhook
        self._load = load
        self._paths = paths
        self._quiet = quiet
        self._commit = _commit()

    def run(self, plan: list[PlanRow], limit: int | None) -> None:
        done: dict[int, list[Attempt]] = {}
        if self._paths.attempts.exists():
            for line in self._paths.attempts.read_text(encoding="utf-8").splitlines():
                attempt = Attempt.model_validate_json(line)
                done.setdefault(attempt.plan_row, []).append(attempt)
        todo = [
            row
            for row in plan
            if not any(a.accepted for a in done.get(row.row, []))
            and len(done.get(row.row, [])) < MAX_ATTEMPTS
        ]
        log(f"{len(plan) - len(todo)} of {len(plan)} plan rows already done or out of attempts")
        session: list[Attempt] = []
        for row in todo[:limit] if limit else todo:
            while True:
                number = len(done.get(row.row, [])) + 1
                attempt = self.attempt(row, number)
                _append(self._paths.attempts, attempt)
                done.setdefault(row.row, []).append(attempt)
                session.append(attempt)
                outcome = "accepted" if attempt.accepted else f"DISCARDED ({attempt.reason})"
                log(f"row {row.row} attempt {number}: {outcome} in {attempt.seconds:.0f} s")
                discards = sum(not a.accepted for a in session)
                if (
                    len(session) >= MIN_ATTEMPTS_FOR_SHARE
                    and discards / len(session) > MAX_DISCARD_SHARE
                ):
                    log(f"stopping: {discards} of {len(session)} attempts discarded (over 15%)")
                    return
                if attempt.accepted or number >= MAX_ATTEMPTS:
                    break

    def attempt(self, row: PlanRow, number: int) -> Attempt:
        started = datetime.now(UTC)
        bundle_id = str(uuid4())
        log(f"row {row.row} attempt {number}: {row.fault_type} ({row.split})")
        result: dict[str, Any] = {"alert": None, "fired_after_s": None, "recovered_after_s": None}
        run: dict[str, Any] | None = None
        try:
            self._ready(row)
            self._webhook.drain()
            run = self._stack.inject(row.fault_type, row.seed)
            injected_at = datetime.fromisoformat(run["started_at"])
            observed_at, received = self._fired(row, injected_at, result)
            self._record(bundle_id, received, observed_at)
            run = self._recover(run, result)
            self._check(bundle_id, observed_at)
            label = self._label(row, bundle_id, run, result, observed_at)
            _append(self._paths.labels, label)
            reason, detail = None, None
        except Discard as discard:
            reason, detail = discard.reason, discard.detail
        except Exception as exc:  # any recorder failure discards the run, with the error logged
            reason, detail = "recorder_error", f"{type(exc).__name__}: {exc}"
        if reason is not None:
            # The next row waits for the alerts to clear; here only the fault is undone.
            for active in self._stack.active_runs():
                self._stack.revert(active["run_id"])
            self._move_to_discarded(bundle_id)
            log(f"  discarded: {reason} {detail or ''}")
        return Attempt(
            plan_row=row.row,
            attempt=number,
            fault_type=row.fault_type,
            split=row.split,
            bundle_id=bundle_id,
            accepted=reason is None,
            reason=reason,
            detail=detail,
            started_at=iso(started),
            seconds=round((datetime.now(UTC) - started).total_seconds(), 1),
            **result,
        )

    def _healthy(self) -> bool:
        return not self._stack.alerts() and not self._stack.active_runs()

    def _ready(self, row: PlanRow) -> None:
        """No alert and no fault, then the row's noise, then a quiet period with enough samples."""
        if _wait(self._healthy, READY_DEADLINE_S) is None:
            raise Discard(
                "stack_unhealthy",
                f"alerts {sorted(a['labels']['alertname'] for a in self._stack.alerts())}",
            )
        self._stack.restart_noise(row.noise_seed)
        warm_at = self._sampler.started_at + DB_WINDOW
        quiet_since = datetime.now(UTC)
        deadline = quiet_since + self._quiet + timedelta(seconds=READY_DEADLINE_S)
        while datetime.now(UTC) < deadline:
            if not self._load.alive():
                raise RuntimeError("the load generator stopped")
            now = datetime.now(UTC)
            if not self._healthy():
                quiet_since = now
            elif now - quiet_since >= self._quiet and now >= warm_at:
                return
            time.sleep(POLL_S)
        raise Discard("stack_unhealthy", "no quiet period before the deadline")

    def _fired(
        self, row: PlanRow, injected_at: datetime, result: dict[str, Any]
    ) -> tuple[datetime, dict[str, Any]]:
        # A minute of slack for clock drift between the containers and the host.
        received = self._webhook.next_firing(injected_at - OBSERVE_AFTER, FIRE_DEADLINE_S)
        if received is None:
            raise Discard("no_alert")
        result["alert"] = alert_name(received.payload)
        result["fired_after_s"] = round((received.at - injected_at).total_seconds(), 1)
        log(f"  {result['alert']} after {result['fired_after_s']:.0f} s")
        if result["alert"] not in FAULTS[row.fault_type].alerts:
            raise Discard("unexpected_alert", result["alert"])
        return received.at + OBSERVE_AFTER, received.payload

    def _record(self, bundle_id: str, alert: dict[str, Any], observed_at: datetime) -> None:
        directory = self._paths.bundles / bundle_id
        directory.mkdir(parents=True)
        _sleep_until(observed_at)
        _write_json(directory / "alert.json", alert)
        _write_json(directory / "alerts_state.json", self._stack.alerts())
        _write_json(directory / "config.json", self._stack.config())
        _write_json(directory / "db_schema.json", self._stack.db_schema())
        time.sleep(INGEST_LAG_S)
        metrics = self._stack.metrics(observed_at)
        logs = self._stack.logs(observed_at)
        changes = self._stack.changes(observed_at)
        samples = self._sampler.window(observed_at)
        _write_json(directory / "metrics.json", metrics)
        _write_jsonl(directory / "logs.jsonl.gz", logs)
        _write_json(directory / "changes.json", changes)
        _write_jsonl(directory / "db_activity.jsonl", samples)
        windows = {
            "metrics": METRICS_WINDOW,
            "logs": LOGS_WINDOW,
            "changes": CHANGES_WINDOW,
            "db_activity": DB_WINDOW,
        }
        _write_json(
            directory / "bundle.json",
            {
                "schema_version": SCHEMA_VERSION,
                "bundle_id": bundle_id,
                "observed_at": iso(observed_at),
                "windows": {
                    name: {"start": iso(observed_at - length), "end": iso(observed_at)}
                    for name, length in windows.items()
                },
                "counts": {
                    "metric_series": sum(
                        len(query["result"]["result"]) for query in metrics["queries"].values()
                    ),
                    "log_lines": len(logs),
                    "changes": len(changes),
                    "db_samples": len(samples),
                },
                "recorder_commit": self._commit,
            },
        )

    def _recover(self, run: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
        reverted = self._stack.revert(run["run_id"])
        cleared = _wait(lambda: not self._stack.alerts(), CLEAR_DEADLINE_S)
        if cleared is None:
            raise Discard(
                "not_recovered",
                f"alerts {sorted(a['labels']['alertname'] for a in self._stack.alerts())}",
            )
        result["recovered_after_s"] = round(cleared, 1)
        return reverted

    def _check(self, bundle_id: str, observed_at: datetime) -> None:
        directory = self._paths.bundles / bundle_id
        start = observed_at - METRICS_WINDOW
        times = self._stack.scrape_times(observed_at, METRICS_WINDOW)
        gap = checks.max_gap(times, start.timestamp(), observed_at.timestamp())
        if gap > checks.MAX_SCRAPE_GAP_S:
            raise Discard("data_gap", f"no Prometheus scrape for {gap:.0f} s")
        if any(pause >= start for pause in self._load.pauses):
            raise Discard("data_gap", "the load generator reported a pause")
        metrics = json.loads((directory / "metrics.json").read_text(encoding="utf-8"))
        samples = [
            json.loads(line)
            for line in (directory / "db_activity.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        if problems := checks.incomplete(metrics, samples):
            raise Discard("incomplete_bundle", ", ".join(problems))

    def _label(
        self,
        row: PlanRow,
        bundle_id: str,
        run: dict[str, Any],
        result: dict[str, Any],
        observed_at: datetime,
    ) -> Label:
        info = FAULTS[row.fault_type]
        context = run.get("context") or {}
        return Label(
            schema_version=SCHEMA_VERSION,
            bundle_id=bundle_id,
            controller_run_id=run["run_id"],
            plan_row=row.row,
            split=row.split,
            fault_type=row.fault_type,
            group=info.group,
            held_out=row.fault_type is HELD_OUT,
            variant=run["params"],
            seed=row.seed,
            noise_seed=row.noise_seed,
            own_change_event=context.get("own_change_event") is not None,
            decoy=context.get("decoy") is not None,
            root_cause_code=info.root_cause_code,
            expected_root_cause=run["expected_root_cause"],
            expected_proposal=run["expected_proposal"],
            alert=result["alert"],
            fired_after_s=result["fired_after_s"],
            recovered_after_s=result["recovered_after_s"],
            injected_at=run["started_at"],
            observed_at=iso(observed_at),
        )

    def _move_to_discarded(self, bundle_id: str) -> None:
        source = self._paths.bundles / bundle_id
        if source.exists():
            self._paths.discarded.mkdir(parents=True, exist_ok=True)
            shutil.move(source, self._paths.discarded / bundle_id)


def _plan(kind: str, paths: Paths) -> list[PlanRow]:
    plan = pilot_plan() if kind == "pilot" else full_plan()
    if paths.plan.exists():
        if read_plan(paths.plan) != plan:
            raise SystemExit(f"{paths.plan} differs from the generated plan; refusing to mix them")
    else:
        write_plan(plan, paths.plan)
    return plan


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=["pilot", "full"])
    parser.add_argument("--limit", type=int, help="record at most this many plan rows")
    parser.add_argument("--quiet-minutes", type=float, default=5.0)
    parser.add_argument("--port", type=int, default=8000, help="webhook port Alertmanager posts to")
    args = parser.parse_args()

    paths = Paths(OUTPUT / "pilot" if args.kind == "pilot" else OUTPUT)
    plan = _plan(args.kind, paths)
    env = read_env(ROOT / ".env")
    stack = Stack(env)
    for active in stack.active_runs():
        log(f"reverting run {active['run_id']} left active by an earlier session")
        stack.revert(active["run_id"])

    webhook = WebhookReceiver(port=args.port)
    sampler = DbSampler(db_conninfo(env))
    load = LoadGenerator(paths.load_log)
    webhook.start()
    sampler.start()
    load.start()
    log(f"load started; warming up for {LOAD_WARMUP_S} s")
    time.sleep(LOAD_WARMUP_S)
    try:
        campaign = Campaign(
            stack, sampler, webhook, load, paths, timedelta(minutes=args.quiet_minutes)
        )
        campaign.run(plan, args.limit)
    finally:
        for active in stack.active_runs():
            stack.revert(active["run_id"])
        stack.stop_noise()
        load.stop()
        sampler.stop()
        webhook.stop()
        log("campaign stopped")


if __name__ == "__main__":
    main()

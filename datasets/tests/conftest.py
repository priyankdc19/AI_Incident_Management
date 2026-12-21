import gzip
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from incident_datasets.campaign import Paths
from incident_datasets.faults import FAULTS, HELD_OUT
from incident_datasets.plan import PlanRow, Split, write_plan
from incident_datasets.schema import SCHEMA_VERSION, Label

from fault_controller.faults import FaultType

OBSERVED_AT = "2026-12-20T10:00:00Z"
PROPOSALS: dict[FaultType, dict[str, Any]] = {
    FaultType.WORKER_PAUSED: {"action": "set_worker_concurrency", "params": {"concurrency": 2}},
    FaultType.API_DOWN: {"action": "restart_service", "params": {"service": "api"}},
    FaultType.LOCK_CONTENTION: {"action": "terminate_blocking_session", "params": {"pid": 4242}},
    FaultType.TRANSIENT_SPIKE: {"action": "no_action_monitor", "params": {}},
}


class Recording:
    """A small recording on disk: plan, labels and complete bundles, built row by row."""

    def __init__(self, root: Path) -> None:
        self.paths = Paths(root)
        self.plan: list[PlanRow] = []
        self.labels: list[Label] = []

    def add(
        self,
        fault: FaultType,
        split: Split,
        alert: str = "ApiHighErrorRate",
        changes: list[tuple[str, str]] = (),  # type: ignore[assignment]
        log_line: str = "GET /api/companies 200",
    ) -> Label:
        n = len(self.plan)
        row = PlanRow(row=n, fault_type=fault, seed=1000 + n, noise_seed=5000 + n, split=split)
        info = FAULTS[fault]
        label = Label(
            schema_version=SCHEMA_VERSION,
            bundle_id=f"bundle-{n:03d}",
            controller_run_id=f"run-{n:03d}",
            plan_row=n,
            split=split,
            fault_type=fault,
            group=info.group,
            held_out=fault == HELD_OUT,
            variant={},
            seed=row.seed,
            noise_seed=row.noise_seed,
            own_change_event=False,
            decoy=False,
            root_cause_code=info.root_cause_code,
            expected_root_cause=f"cause sentence number {n}",
            expected_proposal=PROPOSALS[fault],
            alert=alert,
            fired_after_s=80.0,
            recovered_after_s=60.0,
            injected_at="2026-12-20T09:58:00Z",
            observed_at=OBSERVED_AT,
        )
        self.plan.append(row)
        self.labels.append(label)
        self._bundle(label, alert, changes, log_line)
        return label

    def _bundle(
        self, label: Label, alert: str, changes: list[tuple[str, str]], log_line: str
    ) -> None:
        directory = self.paths.bundles / label.bundle_id
        directory.mkdir(parents=True)
        payload = {"alerts": [{"status": "firing", "labels": {"alertname": alert}}]}
        events = [
            {"occurred_at": f"2026-12-20T09:{i:02d}:00Z", "kind": kind, "description": text}
            for i, (kind, text) in enumerate(changes)
        ]
        window = {"start": "2026-12-20T09:30:00Z", "end": OBSERVED_AT}
        files: dict[str, Any] = {
            "alert.json": payload,
            "alerts_state.json": [],
            "changes.json": events,
            "config.json": {"ok": True, "config": {}},
            "db_schema.json": {},
            "metrics.json": {"queries": {}},
            "bundle.json": {
                "schema_version": SCHEMA_VERSION,
                "bundle_id": label.bundle_id,
                "observed_at": OBSERVED_AT,
                "windows": {"logs": window},
                "counts": {"log_lines": 1},
                "recorder_commit": "abc",
            },
        }
        for name, value in files.items():
            (directory / name).write_text(json.dumps(value), encoding="utf-8")
        (directory / "db_activity.jsonl").write_text("{}\n", encoding="utf-8")
        line = json.dumps({"line": log_line}) + "\n"
        (directory / "logs.jsonl.gz").write_bytes(gzip.compress(line.encode()))

    def save(self) -> None:
        write_plan(self.plan, self.paths.plan)
        self.paths.labels.write_text(
            "".join(label.model_dump_json() + "\n" for label in self.labels), encoding="utf-8"
        )


@pytest.fixture
def recording(tmp_path: Path) -> Callable[[], Recording]:
    return lambda: Recording(tmp_path)

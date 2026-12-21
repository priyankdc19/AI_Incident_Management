"""The record types of a recording: attempts, labels and bundle metadata (docs/DATASETS.md 3, 4)."""

from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from fault_controller.faults import FaultType
from incident_datasets.plan import Split

SCHEMA_VERSION = 1

# Every file an accepted bundle holds.
BUNDLE_FILES = frozenset(
    {
        "alert.json",
        "alerts_state.json",
        "bundle.json",
        "changes.json",
        "config.json",
        "db_activity.jsonl",
        "db_schema.json",
        "logs.jsonl.gz",
        "metrics.json",
    }
)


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
    model_config = ConfigDict(extra="forbid")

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


class Window(BaseModel):
    start: str
    end: str


class BundleMeta(BaseModel):
    """`bundle.json`."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int
    bundle_id: str
    observed_at: str
    windows: dict[str, Window]
    counts: dict[str, int]
    recorder_commit: str


def read_jsonl[T: BaseModel](path: Path, model: type[T]) -> list[T]:
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    return [model.model_validate_json(line) for line in lines if line]


def label_secrets(label: Label) -> list[str]:
    """Label values that must never appear in its bundle."""
    return [
        label.controller_run_id,
        str(label.seed),
        str(label.noise_seed),
        label.expected_root_cause,
        "ground_truth",
    ]

"""Dataset validators (docs/DATASETS.md 5.2, 6.2). Each returns its problems; none means pass."""

import json
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path

from incident_catalog.actions import Proposal
from pydantic import ValidationError

from incident_datasets.campaign import Paths
from incident_datasets.checks import leak_hits
from incident_datasets.faults import FAULTS, HELD_OUT
from incident_datasets.plan import PlanRow, Split
from incident_datasets.schema import (
    BUNDLE_FILES,
    SCHEMA_VERSION,
    BundleMeta,
    Label,
    label_secrets,
)


def schemas(paths: Paths, labels: list[Label]) -> list[str]:
    """Every label has a complete bundle with valid metadata, and every bundle has a label."""
    problems = []
    labelled = {label.bundle_id for label in labels}
    on_disk = {path.name for path in paths.bundles.iterdir()} if paths.bundles.exists() else set()
    problems += [f"bundle {b} has no label" for b in sorted(on_disk - labelled)]
    problems += [f"label {b} has no bundle" for b in sorted(labelled - on_disk)]
    for label in labels:
        if label.schema_version != SCHEMA_VERSION:
            problems.append(f"label {label.bundle_id}: schema_version {label.schema_version}")
        directory = paths.bundles / label.bundle_id
        if not directory.exists():
            continue
        files = {path.name for path in directory.iterdir()}
        if files != BUNDLE_FILES:
            problems.append(
                f"bundle {label.bundle_id}: missing {sorted(BUNDLE_FILES - files)}, "
                f"extra {sorted(files - BUNDLE_FILES)}"
            )
            continue
        try:
            meta = BundleMeta.model_validate_json((directory / "bundle.json").read_bytes())
        except ValidationError as exc:
            problems.append(f"bundle {label.bundle_id}: bundle.json {exc.error_count()} errors")
            continue
        if meta.bundle_id != label.bundle_id or meta.schema_version != SCHEMA_VERSION:
            problems.append(f"bundle {label.bundle_id}: bundle.json id or version mismatch")
        if meta.observed_at != label.observed_at:
            problems.append(f"bundle {label.bundle_id}: observed_at differs from its label")
    return problems


def splits(labels: list[Label], plan: list[PlanRow]) -> list[str]:
    """Labels follow the plan, one per row, and no bundle id or seed crosses splits."""
    problems = []
    rows = {row.row: row for row in plan}
    per_row: dict[int, int] = defaultdict(int)
    for label in labels:
        per_row[label.plan_row] += 1
        row = rows.get(label.plan_row)
        if row is None:
            problems.append(f"{label.bundle_id}: plan row {label.plan_row} not in the plan")
            continue
        planned = (row.fault_type, row.seed, row.noise_seed, row.split)
        if planned != (label.fault_type, label.seed, label.noise_seed, label.split):
            problems.append(f"{label.bundle_id}: differs from plan row {row.row}")
    problems += [f"plan row {r} has {n} bundles" for r, n in sorted(per_row.items()) if n > 1]
    for name, key in (
        ("bundle id", lambda label: label.bundle_id),
        ("seed", lambda label: label.seed),
        ("noise seed", lambda label: label.noise_seed),
    ):
        problems += _crossing(labels, name, key)
    return problems


def _crossing(labels: list[Label], name: str, key: Callable[[Label], object]) -> list[str]:
    seen: dict[object, set[Split]] = defaultdict(set)
    for label in labels:
        seen[key(label)].add(label.split)
    return [
        f"{name} {value} is in {sorted(split.value for split in s)}"
        for value, s in seen.items()
        if len(s) > 1
    ]


def held_out(labels: list[Label]) -> list[str]:
    """The held-out fault is flagged as such and recorded only for test (or the pilot)."""
    problems = []
    for label in labels:
        if label.held_out != (label.fault_type == HELD_OUT):
            problems.append(f"{label.bundle_id}: held_out flag is {label.held_out}")
        if label.fault_type == HELD_OUT and label.split not in (Split.TEST, Split.PILOT):
            problems.append(f"{label.bundle_id}: {HELD_OUT} in {label.split}")
    return problems


def catalog(labels: list[Label]) -> list[str]:
    """Expected proposals are valid catalog actions; codes and groups match the fault table."""
    problems = []
    for label in labels:
        try:
            Proposal.model_validate(label.expected_proposal)
        except ValidationError as exc:
            problems.append(f"{label.bundle_id}: proposal not in catalog ({exc.error_count()})")
        info = FAULTS[label.fault_type]
        if (label.root_cause_code, label.group) != (info.root_cause_code, info.group):
            problems.append(f"{label.bundle_id}: code or group differs from the fault table")
    return problems


def leakage(paths: Paths, labels: list[Label]) -> list[str]:
    """No bundle names a fault or cause, or holds its own label's values."""
    problems = []
    for label in labels:
        directory = paths.bundles / label.bundle_id
        if directory.exists():
            hits = leak_hits(directory, label_secrets(label))
            problems += [f"{label.bundle_id}: {hit}" for hit in hits[:5]]
    return problems


def history_reports(reports_dir: Path, labels: list[Label]) -> list[str]:
    """History reports exist only for history bundles (each report is `<bundle_id>.json`)."""
    if not reports_dir.exists():
        return []
    split_of = {label.bundle_id: label.split for label in labels}
    problems = []
    for path in sorted(reports_dir.glob("*.json")):
        bundle_id = json.loads(path.read_text(encoding="utf-8")).get("bundle_id", path.stem)
        if split_of.get(bundle_id) != Split.HISTORY:
            problems.append(f"{path.name}: report for a {split_of.get(bundle_id)} bundle")
    return problems

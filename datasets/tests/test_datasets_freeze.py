from collections.abc import Callable
from typing import Any

from incident_datasets import freeze
from incident_datasets.plan import Split

from fault_controller.faults import FaultType


def _recording(make: Callable[[], Any]) -> Any:
    rec = make()
    rec.add(FaultType.API_DOWN, Split.DEV, alert="ApiUnavailable")
    rec.add(FaultType.LOCK_CONTENTION, Split.TEST)
    rec.add(FaultType.WORKER_PAUSED, Split.TEST, alert="JobBacklogGrowing")
    return rec


def test_manifest_covers_only_test_bundles_and_their_labels(
    recording: Callable[[], Any],
) -> None:
    rec = _recording(recording)
    lines = freeze.test_manifest(rec.paths, rec.labels).splitlines()
    paths = [line.split("  ")[1] for line in lines]
    assert len(lines) == 2 * 10  # 9 bundle files and 1 label per test bundle
    assert not any("bundle-000" in path for path in paths)
    assert "labels/bundle-001" in paths


def test_manifest_changes_when_a_test_file_or_label_changes(
    recording: Callable[[], Any],
) -> None:
    rec = _recording(recording)
    before = freeze.test_manifest(rec.paths, rec.labels)
    (rec.paths.bundles / "bundle-000" / "config.json").write_text("{}", encoding="utf-8")
    assert freeze.test_manifest(rec.paths, rec.labels) == before  # dev bundle: no change
    (rec.paths.bundles / "bundle-002" / "config.json").write_text("{}", encoding="utf-8")
    after_file = freeze.test_manifest(rec.paths, rec.labels)
    assert after_file != before
    rec.labels[1] = rec.labels[1].model_copy(update={"alert": "ApiHighLatency"})
    assert freeze.test_manifest(rec.paths, rec.labels) != after_file


def test_splits_manifest_maps_bundle_ids_to_splits_without_fault_names(
    recording: Callable[[], Any],
) -> None:
    rec = _recording(recording)
    text = freeze.splits_manifest(rec.labels)
    assert text.startswith('{\n "bundle-000": "dev",')
    assert not any(fault.value in text for fault in FaultType)

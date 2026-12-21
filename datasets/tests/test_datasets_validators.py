from collections.abc import Callable
from typing import Any

from incident_datasets import validators
from incident_datasets.plan import Split

from fault_controller.faults import FaultType


def _clean(make: Callable[[], Any]) -> Any:
    rec = make()
    rec.add(FaultType.WORKER_PAUSED, Split.HISTORY, alert="JobBacklogGrowing")
    rec.add(FaultType.API_DOWN, Split.DEV, alert="ApiUnavailable")
    rec.add(FaultType.LOCK_CONTENTION, Split.TEST)
    rec.save()
    return rec


def test_a_clean_recording_passes_every_validator(recording: Callable[[], Any]) -> None:
    rec = _clean(recording)
    assert validators.schemas(rec.paths, rec.labels) == []
    assert validators.splits(rec.labels, rec.plan) == []
    assert validators.held_out(rec.labels) == []
    assert validators.catalog(rec.labels) == []
    assert validators.leakage(rec.paths, rec.labels) == []
    assert validators.history_reports(rec.paths.root / "history_reports", rec.labels) == []


def test_missing_file_and_unlabelled_bundle_fail_schemas(
    recording: Callable[[], Any],
) -> None:
    rec = _clean(recording)
    (rec.paths.bundles / "bundle-000" / "config.json").unlink()
    (rec.paths.bundles / "stray").mkdir()
    problems = validators.schemas(rec.paths, rec.labels)
    assert any("bundle-000: missing ['config.json']" in p for p in problems)
    assert "bundle stray has no label" in problems


def test_a_seed_in_two_splits_and_a_label_off_plan_fail_splits(
    recording: Callable[[], Any],
) -> None:
    rec = _clean(recording)
    rec.labels[1] = rec.labels[1].model_copy(update={"seed": rec.labels[0].seed})
    problems = validators.splits(rec.labels, rec.plan)
    assert "seed 1000 is in ['dev', 'history']" in problems
    assert "bundle-001: differs from plan row 1" in problems


def test_held_out_fault_outside_test_fails(recording: Callable[[], Any]) -> None:
    rec = recording()
    label = rec.add(FaultType.LOCK_CONTENTION, Split.DEV)
    assert validators.held_out([label]) == ["bundle-000: lock_contention in dev"]


def test_proposal_outside_the_catalog_fails(recording: Callable[[], Any]) -> None:
    rec = _clean(recording)
    bad = rec.labels[0].model_copy(
        update={"expected_proposal": {"action": "drop_database", "params": {}}}
    )
    assert validators.catalog([bad]) == ["bundle-000: proposal not in catalog (1)"]


def test_leakage_finds_fault_words_and_label_values(recording: Callable[[], Any]) -> None:
    rec = recording()
    rec.add(FaultType.API_DOWN, Split.DEV, log_line="worker paused by operator")
    rec.add(FaultType.API_DOWN, Split.DEV, log_line="batch 1001 done")
    rec.add(FaultType.API_DOWN, Split.DEV, log_line="cause sentence number 2")
    problems = validators.leakage(rec.paths, rec.labels)
    assert [p.split(":")[0] for p in problems] == ["bundle-000", "bundle-001", "bundle-002"]


def test_history_report_for_a_dev_bundle_fails(recording: Callable[[], Any]) -> None:
    rec = _clean(recording)
    reports = rec.paths.root / "history_reports"
    reports.mkdir()
    (reports / "bundle-000.json").write_text('{"bundle_id": "bundle-000"}', encoding="utf-8")
    (reports / "bundle-001.json").write_text('{"bundle_id": "bundle-001"}', encoding="utf-8")
    problems = validators.history_reports(reports, rec.labels)
    assert problems == ["bundle-001.json: report for a dev bundle"]

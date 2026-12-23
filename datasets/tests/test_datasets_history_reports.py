from typing import Any

from incident_datasets.history_reports import (
    Postmortem,
    TimelineEntry,
    pilot_labels,
    problems,
    wrong_first,
)
from incident_datasets.plan import Split

from fault_controller.faults import FaultType

DIGEST = '- ApiHighErrorRate fired at 09:30:14: "More than 5% of requests fail" (value 53.03%)'


def _report(summary: str) -> Postmortem:
    return Postmortem(
        title="API errors",
        summary=summary,
        timeline=[TimelineEntry(time="09:30:14", event="ApiHighErrorRate fired")],
        evidence=["value 53.03%"],
        first_hypothesis=None,
        root_cause="cause",
        fix="fix",
        prevention=["check"],
    )


def test_a_report_using_only_evidence_numbers_and_quotes_passes(recording: Any) -> None:
    label = recording().add(FaultType.API_DOWN, Split.HISTORY)
    report = _report('The alert said "More than 5% of requests fail" at 09:30:14.')
    assert problems(report, DIGEST, label) == []


def test_an_invented_number_or_quote_is_rejected(recording: Any) -> None:
    label = recording().add(FaultType.API_DOWN, Split.HISTORY)
    report = _report('Errors reached 61% and the log said "connection refused".')
    found = problems(report, DIGEST, label)
    assert any("number 61" in item for item in found)
    assert any("connection refused" in item for item in found)


def test_words_that_say_the_incident_was_staged_are_rejected(recording: Any) -> None:
    label = recording().add(FaultType.API_DOWN, Split.HISTORY)
    found = problems(_report("The failure was injected during a test run."), DIGEST, label)
    assert len([item for item in found if "forbidden" in item]) == 2


def test_recording_identifiers_are_rejected(recording: Any) -> None:
    label = recording().add(FaultType.API_DOWN, Split.HISTORY)
    found = problems(_report(f"api_down seen, seed {label.seed}"), DIGEST + str(label.seed), label)
    assert {"identifier 'api_down'", f"identifier '{label.seed}'"} <= set(found)


def test_about_a_quarter_of_bundles_get_a_wrong_first_hypothesis() -> None:
    share = sum(wrong_first(f"bundle-{n}") for n in range(2000)) / 2000
    assert 0.2 < share < 0.3


def test_the_pilot_takes_the_first_run_of_ten_different_faults(recording: Any) -> None:
    base = recording().add(FaultType.API_DOWN, Split.HISTORY)
    faults = [f for f in FaultType if f != FaultType.LOCK_CONTENTION]
    labels = [
        base.model_copy(update={"fault_type": fault, "plan_row": 2 * n + extra})
        for n, fault in enumerate(faults)
        for extra in (1, 0)
    ]
    chosen = pilot_labels(labels)
    assert len(chosen) == 10
    assert len({label.fault_type for label in chosen}) == 10
    assert all(label.plan_row % 2 == 0 for label in chosen)

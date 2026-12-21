from collections.abc import Callable
from typing import Any

import pytest
from incident_datasets import baselines
from incident_datasets.baselines import Case, Score
from incident_datasets.plan import Split

from fault_controller.faults import FaultType


def _case(n: int, code: str, alert: str, change: str | None, group: str = "errors") -> Case:
    return Case(f"b{n}", group, alert, change, code)


FLAG = "flag_change: feature flag rollout batch applied"
TRAIN = [
    _case(
        1, "connection_leak", "ApiHighErrorRate", "flag_change: feature flag rollout batch applied"
    ),
    _case(2, "connection_leak", "ApiHighErrorRate", "deploy: worker base image refreshed"),
    _case(
        3,
        "faulty_feature_flag",
        "ApiHighErrorRate",
        "flag_change: feature flag rollout batch applied",
    ),
    _case(
        4,
        "faulty_feature_flag",
        "ApiHighErrorRate",
        "flag_change: feature flag rollout batch applied",
    ),
    _case(5, "service_down", "ApiUnavailable", None, "easy"),
]


def test_majority_breaks_ties_alphabetically() -> None:
    assert baselines.majority(TRAIN)(TRAIN[0]) == "connection_leak"


def test_alert_lookup_uses_the_most_common_cause_per_alert() -> None:
    predict = baselines.alert_lookup(TRAIN)
    assert predict(_case(9, "x", "ApiUnavailable", None)) == "service_down"
    assert predict(_case(9, "x", "ApiHighErrorRate", None)) == "connection_leak"
    assert predict(_case(9, "x", "JobFailureRate", None)) == "connection_leak"  # unseen: majority


def test_blame_latest_change_follows_the_change_text() -> None:
    predict = baselines.blame_latest_change(TRAIN)
    assert predict(_case(9, "x", "ApiHighErrorRate", FLAG)) == "faulty_feature_flag"
    assert predict(_case(9, "x", "ApiHighErrorRate", "network: policy")) == "connection_leak"


def test_leave_one_out_never_sees_the_case_it_predicts() -> None:
    cases = [_case(1, "a", "X", None), _case(2, "b", "Y", None)]
    assert baselines.leave_one_out(baselines.alert_lookup, cases) == {"b1": False, "b2": False}


def test_run_scores_per_group_on_train_or_leave_one_out() -> None:
    fitted = baselines.run(TRAIN, TRAIN)["alert-name lookup"]
    assert (fitted["all"], fitted["easy"], fitted["errors"]) == (
        Score(3, 5),
        Score(1, 1),
        Score(2, 4),
    )
    assert baselines.run(TRAIN, None)["majority class"]["all"].total == 5


def test_validity_flags_a_baseline_over_40_percent_on_latency_or_errors() -> None:
    ok = {"all": Score(1, 1), "latency": Score(4, 10), "errors": Score(0, 10)}
    high = {"all": Score(1, 1), "latency": Score(5, 10), "errors": Score(0, 10)}
    assert baselines.validity({"alert-name lookup": ok, "blame latest change": ok}) == []
    assert baselines.validity({"alert-name lookup": ok, "blame latest change": high}) == [
        "blame latest change scores 50% on latency"
    ]


@pytest.mark.parametrize(
    ("score", "expected"),
    [(Score(0, 10), (0.0, 0.2775)), (Score(5, 10), (0.2366, 0.7634)), (Score(0, 0), (0.0, 1.0))],
)
def test_wilson_interval(score: Score, expected: tuple[float, float]) -> None:
    low, high = baselines.wilson(score)
    assert (round(low, 4), round(high, 4)) == expected


def test_bundle_inputs_reads_the_firing_alert_and_latest_change(
    recording: Callable[[], Any],
) -> None:
    rec = recording()
    rec.add(
        FaultType.API_DOWN,
        Split.DEV,
        alert="ApiUnavailable",
        changes=[("deploy", "deploy: a"), ("config_change", "config update: api settings")],
    )
    bundle = rec.paths.bundles / "bundle-000"
    assert baselines.bundle_inputs(bundle) == (
        "ApiUnavailable",
        "config_change: config update: api settings",
    )

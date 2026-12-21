"""Non-LLM baselines (docs/SPEC.md 8): majority class, alert-name lookup, blame latest change.

Each baseline is fitted on labelled cases and predicts a root-cause code from the bundle alone.
They are fitted on the history split (what IncidentPilot's RAG knows) and scored on unseen cases
(decision 39). Fitting and scoring on the same cases would let a lookup memorise near-unique keys
(the text of the latest change): on the pilot that scored 79% while learning nothing. The pilot
has no history split, so it is scored leave-one-out, which is informative only.
"""

import json
import math
from collections import Counter, defaultdict
from collections.abc import Callable, Hashable
from dataclasses import dataclass
from pathlib import Path

from incident_datasets.faults import Group

UNKNOWN = "unknown"
VALIDITY_GROUPS = (Group.LATENCY, Group.ERRORS)
VALIDITY_MAX_ACCURACY = 0.40


@dataclass(frozen=True)
class Case:
    """What a baseline may read (from the bundle) and the answer it is scored against."""

    bundle_id: str
    group: str
    alert: str
    latest_change: str | None
    root_cause_code: str


def bundle_inputs(bundle_dir: Path) -> tuple[str, str | None]:
    """The alert name and the latest change event ("kind: description") at observed_at."""
    alert = json.loads((bundle_dir / "alert.json").read_text(encoding="utf-8"))
    firing = [a for a in alert["alerts"] if a["status"] == "firing"]
    changes = json.loads((bundle_dir / "changes.json").read_text(encoding="utf-8"))
    latest = max(changes, key=lambda change: change["occurred_at"], default=None)
    name = firing[0]["labels"]["alertname"]
    return name, None if latest is None else f"{latest['kind']}: {latest['description']}"


Predictor = Callable[[Case], str]


def _most_common(codes: list[str]) -> str:
    """The most frequent code; ties go to the alphabetically first, so results are reproducible."""
    counts = Counter(codes)
    return min(counts, key=lambda code: (-counts[code], code)) if counts else UNKNOWN


def _lookup(train: list[Case], key: Callable[[Case], Hashable]) -> Predictor:
    by_key: dict[Hashable, list[str]] = defaultdict(list)
    for case in train:
        by_key[key(case)].append(case.root_cause_code)
    table = {k: _most_common(codes) for k, codes in by_key.items()}
    fallback = _most_common([case.root_cause_code for case in train])
    return lambda case: table.get(key(case), fallback)


def majority(train: list[Case]) -> Predictor:
    code = _most_common([case.root_cause_code for case in train])
    return lambda case: code


def alert_lookup(train: list[Case]) -> Predictor:
    """The cause most often behind this alert name."""
    return _lookup(train, lambda case: case.alert)


def blame_latest_change(train: list[Case]) -> Predictor:
    """The cause most often behind this latest change event (by kind and text)."""
    return _lookup(train, lambda case: case.latest_change)


BASELINES: dict[str, Callable[[list[Case]], Predictor]] = {
    "majority class": majority,
    "alert-name lookup": alert_lookup,
    "blame latest change": blame_latest_change,
}


@dataclass(frozen=True)
class Score:
    correct: int
    total: int

    @property
    def accuracy(self) -> float:
        return self.correct / self.total if self.total else 0.0


def leave_one_out(fit: Callable[[list[Case]], Predictor], cases: list[Case]) -> dict[str, bool]:
    """Whether each case is predicted correctly by the baseline fitted on the others."""
    return {
        case.bundle_id: fit(cases[:i] + cases[i + 1 :])(case) == case.root_cause_code
        for i, case in enumerate(cases)
    }


def wilson(score: Score, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson score interval for a proportion."""
    n = score.total
    if n == 0:
        return 0.0, 1.0
    p = score.correct / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, centre - half), min(1.0, centre + half)


def validity(results: dict[str, dict[str, Score]]) -> list[str]:
    """Lookup and blame-latest-change must each stay at or under 40% on latency and errors."""
    failures = []
    for baseline in ("alert-name lookup", "blame latest change"):
        for group in VALIDITY_GROUPS:
            accuracy = results[baseline][group].accuracy
            if accuracy > VALIDITY_MAX_ACCURACY:
                failures.append(f"{baseline} scores {accuracy:.0%} on {group}")
    return failures


def run(cases: list[Case], train: list[Case] | None) -> dict[str, dict[str, Score]]:
    """Accuracy of each baseline fitted on `train`, or leave-one-out without it; per group too."""
    groups = sorted({case.group for case in cases})
    results = {}
    for name, fit in BASELINES.items():
        if train is None:
            correct = leave_one_out(fit, cases)
        else:
            predict = fit(train)
            correct = {case.bundle_id: predict(case) == case.root_cause_code for case in cases}
        results[name] = {"all": _score(cases, correct)} | {
            group: _score([c for c in cases if c.group == group], correct) for group in groups
        }
    return results


def _score(cases: list[Case], correct: dict[str, bool]) -> Score:
    return Score(sum(correct[case.bundle_id] for case in cases), len(cases))

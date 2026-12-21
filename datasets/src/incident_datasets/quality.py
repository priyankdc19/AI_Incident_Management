"""Validates a recording and writes its quality report (docs/DATASETS.md 6.2).

Usage: uv run python -m incident_datasets.quality pilot|full

The pilot report goes to `output/pilot/quality_report.md`; the full one to the committed
`datasets/reports/quality_report.md`. Baselines are scored on the pilot, or on dev for the full
recording, where the benchmark validity check applies. Exits 1 if a validator fails.
"""

import argparse
import json
import statistics
import sys
from collections import Counter, defaultdict

from fault_controller.faults import FAULTS as CONTROLLER_FAULTS
from incident_datasets import baselines, validators
from incident_datasets.campaign import OUTPUT, ROOT, Paths
from incident_datasets.plan import Split, read_plan
from incident_datasets.schema import Attempt, Label, read_jsonl

REPORT = ROOT / "datasets" / "reports" / "quality_report.md"
MAX_DISCARD_SHARE = 0.15
DECOY_TARGET = 0.30
OWN_CHANGE_TARGET = 0.60
GROUP_COLUMNS = ("all", "easy", "errors", "latency", "no_action")


def build(paths: Paths, kind: str) -> tuple[str, bool]:
    """The report text and whether every validator passed."""
    labels = read_jsonl(paths.labels, Label)
    attempts = read_jsonl(paths.attempts, Attempt)
    checks = {
        "schemas": validators.schemas(paths, labels),
        "splits": validators.splits(labels, read_plan(paths.plan)),
        "held-out fault": validators.held_out(labels),
        "catalog": validators.catalog(labels),
        "leakage": validators.leakage(paths, labels),
        "history reports": validators.history_reports(paths.root / "history_reports", labels),
    }
    lines = [f"# Dataset quality report: {kind}", ""]
    commits = sorted({_commit(paths, label) for label in labels})
    lines += [f"{len(labels)} accepted bundles. Recorder commits: {', '.join(commits)}.", ""]
    lines += _counts(labels) + _discards(attempts) + _validators(checks) + _noise(paths, labels)
    lines += _baselines(paths, labels, kind)
    return "\n".join(lines) + "\n", not any(checks.values())


def _commit(paths: Paths, label: Label) -> str:
    meta = (paths.bundles / label.bundle_id / "bundle.json").read_text(encoding="utf-8")
    return str(json.loads(meta)["recorder_commit"])[:12]


def _counts(labels: list[Label]) -> list[str]:
    splits = sorted({label.split.value for label in labels})
    table: dict[str, Counter[str]] = defaultdict(Counter)
    for label in labels:
        table[label.fault_type.value][label.split.value] += 1
    lines = ["## 1. Bundles per fault and split", ""]
    lines += ["| Fault | " + " | ".join(splits) + " | total |", "|---" * (len(splits) + 2) + "|"]
    for fault in sorted(table):
        counts = table[fault]
        cells = " | ".join(str(counts[s]) for s in splits)
        lines.append(f"| `{fault}` | {cells} | {sum(counts.values())} |")
    return [*lines, ""]


def _discards(attempts: list[Attempt]) -> list[str]:
    by_fault: dict[str, list[Attempt]] = defaultdict(list)
    for attempt in attempts:
        by_fault[attempt.fault_type.value].append(attempt)
    discarded = [a for a in attempts if not a.accepted]
    share = len(discarded) / len(attempts) if attempts else 0.0
    verdict = "within" if share <= MAX_DISCARD_SHARE else "OVER"
    lines = [
        "## 2. Discards",
        "",
        f"{len(attempts)} attempts, {len(discarded)} discarded ({share:.0%}, {verdict} the "
        f"{MAX_DISCARD_SHARE:.0%} limit).",
        "",
        "| Fault | Attempts | Discarded | Reasons |",
        "|---|---|---|---|",
    ]
    for fault, rows in sorted(by_fault.items()):
        reasons = Counter(a.reason for a in rows if not a.accepted)
        text = ", ".join(f"{r} x{n}" for r, n in sorted(reasons.items(), key=str)) or "-"
        lines.append(f"| `{fault}` | {len(rows)} | {sum(reasons.values())} | {text} |")
    return [*lines, ""]


def _validators(checks: dict[str, list[str]]) -> list[str]:
    lines = ["## 3. Validators", ""]
    for name, problems in checks.items():
        lines.append(f"- **{name}:** {'pass' if not problems else f'FAIL ({len(problems)})'}")
        lines += [f"  - {problem}" for problem in problems[:10]]
    return [*lines, ""]


def _noise(paths: Paths, labels: list[Label]) -> list[str]:
    changes = [
        len(json.loads((paths.bundles / label.bundle_id / "changes.json").read_text("utf-8")))
        for label in labels
    ]
    decoys = sum(label.decoy for label in labels)
    with_own = [label for label in labels if CONTROLLER_FAULTS[label.fault_type].own_change]
    own = sum(label.own_change_event for label in with_own)
    lines = ["## 4. Noise", ""]
    if changes:
        lines.append(
            f"- Change events per bundle (2-hour window): mean {statistics.mean(changes):.1f}, "
            f"min {min(changes)}, max {max(changes)}."
        )
    lines += [
        f"- Decoy change before the incident: {decoys} of {len(labels)} "
        f"({_share(decoys, len(labels))}, target {DECOY_TARGET:.0%}).",
        f"- Own change event, for faults that have one: {own} of {len(with_own)} "
        f"({_share(own, len(with_own))}, target {OWN_CHANGE_TARGET:.0%}).",
        "",
    ]
    return lines


def _share(part: int, whole: int) -> str:
    return f"{part / whole:.0%}" if whole else "-"


def _baselines(paths: Paths, labels: list[Label], kind: str) -> list[str]:
    def cases(split: Split) -> list[baselines.Case]:
        return [_case(paths, label) for label in labels if label.split == split]

    if kind == "pilot":
        scored, train = cases(Split.PILOT), None
        how = "leave-one-out (each case predicted from the other pilot cases)"
    else:
        scored, train = cases(Split.DEV), cases(Split.HISTORY)
        how = f"fitted on the {len(train)} history cases"
    lines = [
        f"## 5. Baselines on {'pilot' if kind == 'pilot' else 'dev'} ({len(scored)} cases)",
        "",
        f"Root-cause accuracy, {how}, with 95% Wilson intervals.",
        "",
        "| Baseline | " + " | ".join(GROUP_COLUMNS) + " |",
        "|---" * (len(GROUP_COLUMNS) + 1) + "|",
    ]
    if not scored:
        return [*lines, "", "No cases yet.", ""]
    results = baselines.run(scored, train)
    for name, scores in results.items():
        cells = [_cell(scores[g]) if g in scores else "-" for g in GROUP_COLUMNS]
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    failures = baselines.validity(results)
    verdict = "passes" if not failures else "FAILS: " + "; ".join(failures)
    note = "" if kind == "full" else " (pilot: 2 runs per fault, informative only)"
    lines += [
        "",
        f"**Benchmark validity check{note}:** alert-name lookup and blame latest change at most "
        f"{baselines.VALIDITY_MAX_ACCURACY:.0%} on latency and errors; {verdict}.",
        "",
    ]
    return lines


def _case(paths: Paths, label: Label) -> baselines.Case:
    alert, latest = baselines.bundle_inputs(paths.bundles / label.bundle_id)
    return baselines.Case(label.bundle_id, label.group, alert, latest, label.root_cause_code)


def _cell(score: baselines.Score) -> str:
    low, high = baselines.wilson(score)
    return f"{score.accuracy:.0%} ({low:.0%}-{high:.0%}, n={score.total})"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=["pilot", "full"])
    args = parser.parse_args()
    paths = Paths(OUTPUT / "pilot" if args.kind == "pilot" else OUTPUT)
    text, passed = build(paths, args.kind)
    target = paths.root / "quality_report.md" if args.kind == "pilot" else REPORT
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="\n")
    print(text)
    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()

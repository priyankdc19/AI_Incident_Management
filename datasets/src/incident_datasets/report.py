"""Summarises a recording: time per run, discards and the leakage scan of every accepted bundle.

Usage: uv run python -m incident_datasets.report pilot|full
"""

import argparse
import statistics
from collections import Counter, defaultdict
from pathlib import Path

from incident_datasets.campaign import OUTPUT, Attempt, Label, Paths
from incident_datasets.checks import leak_hits


def _read[T: (Attempt, Label)](path: Path, model: type[T]) -> list[T]:
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    return [model.model_validate_json(line) for line in lines if line]


def _secrets(label: Label) -> list[str]:
    """Label values that must never appear in the bundle."""
    return [
        label.controller_run_id,
        str(label.seed),
        str(label.noise_seed),
        label.expected_root_cause,
    ]


def build(paths: Paths) -> str:
    attempts = _read(paths.attempts, Attempt)
    labels = {label.bundle_id: label for label in _read(paths.labels, Label)}
    accepted = [a for a in attempts if a.accepted]
    lines = [
        f"# Recording report: {paths.root.name}",
        "",
        f"Attempts {len(attempts)}, accepted {len(accepted)}, discarded "
        f"{len(attempts) - len(accepted)}.",
        "",
        "| Fault | Attempts | Accepted | Discards | Median s per run | Alert | Fired after s |",
        "|---|---|---|---|---|---|---|",
    ]
    by_fault: dict[str, list[Attempt]] = defaultdict(list)
    for attempt in attempts:
        by_fault[attempt.fault_type].append(attempt)
    for fault, rows in sorted(by_fault.items()):
        ok = [a for a in rows if a.accepted]
        reasons = Counter(a.reason for a in rows if not a.accepted)
        median = statistics.median(a.seconds for a in rows)
        alerts = sorted({a.alert for a in ok if a.alert})
        fired = ", ".join(f"{a.fired_after_s:.0f}" for a in ok if a.fired_after_s is not None)
        lines.append(
            f"| `{fault}` | {len(rows)} | {len(ok)} | "
            f"{', '.join(f'{r} x{n}' for r, n in reasons.items()) or '-'} | {median:.0f} | "
            f"{', '.join(alerts) or '-'} | {fired or '-'} |"
        )
    if attempts:
        seconds = [a.seconds for a in attempts]
        lines += [
            "",
            f"Time per attempt: median {statistics.median(seconds):.0f} s, mean "
            f"{statistics.mean(seconds):.0f} s, max {max(seconds):.0f} s.",
        ]
    details = [a for a in attempts if not a.accepted]
    if details:
        lines += ["", "## Discards", ""]
        lines += [
            f"- row {a.plan_row} attempt {a.attempt} `{a.fault_type}`: {a.reason} {a.detail or ''}"
            for a in details
        ]
    lines += ["", "## Leakage scan", ""]
    for attempt in accepted:
        label = labels[attempt.bundle_id]
        hits = leak_hits(paths.bundles / attempt.bundle_id, _secrets(label))
        sizes = sum(f.stat().st_size for f in (paths.bundles / attempt.bundle_id).iterdir())
        status = "clean" if not hits else f"{len(hits)} hits"
        lines.append(f"- `{attempt.bundle_id}` ({sizes / 1e6:.1f} MB): {status}")
        lines += [f"  - {hit}" for hit in hits[:10]]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=["pilot", "full"])
    args = parser.parse_args()
    paths = Paths(OUTPUT / "pilot" if args.kind == "pilot" else OUTPUT)
    text = build(paths)
    (paths.root / "report.md").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()

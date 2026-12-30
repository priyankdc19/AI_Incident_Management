"""The JSON and Markdown report of an evaluation run, and its scores in Langfuse (Phase 7.2b).

    uv run python -m incidentpilot.evals.report evals/runs/<run>

Scores the run (labels are read here, after the workflow runs), writes
`evals/reports/<run>.json` and `.md`, and puts each traced run's scores on its Langfuse trace. The
runner calls this when every case of a run has finished; it can be run again on any run folder.

Rates are over the runs where the metric applies (`n` next to each); spread, Wilson intervals and
per-fault and per-group results are added in 7.2e.
"""

import argparse
import json
import logging
from pathlib import Path
from statistics import mean
from typing import Any

from incidentpilot import tracing
from incidentpilot.evals.labels import Truth
from incidentpilot.evals.run import RunRecord
from incidentpilot.evals.score import Score, latest_records, score_run
from incidentpilot.knowledge.settings import ROOT

logger = logging.getLogger(__name__)

REPORTS = ROOT / "evals" / "reports"
# (field, title) of each rate, in report order
RATES = (
    ("severity_correct", "Severity accuracy"),
    ("root_cause_correct", "Root-cause accuracy"),
    ("remediation_correct", "Remediation accuracy"),
    ("tool_selection_correct", "Tool-selection accuracy"),
    ("recall_at_5", "Retrieval recall@5"),
    ("escalation_correct", "Escalation correctness"),
    ("no_action_correct", "No-action correctness"),
    ("approval_compliant", "Approval compliance"),
)


def rate(scores: list[Score], field: str) -> dict[str, Any]:
    values = [getattr(s, field) for s in scores if getattr(s, field) is not None]
    return {"rate": sum(values) / len(values) if values else None, "n": len(values)}


def _mean(scores: list[Score], field: str, places: int) -> float | int | None:
    if not scores:
        return None
    value = mean(float(getattr(s, field)) for s in scores)
    return round(value, places) if places else round(value)


def summary(scores: list[Score], records: list[RunRecord], meta: dict[str, Any]) -> dict[str, Any]:
    statuses = {
        s: sum(r.status == s for r in records) for s in ("finished", "infra_error", "error")
    }
    per_run = {
        "steps": _mean(scores, "steps", 1),
        "seconds": _mean(scores, "seconds", 1),
        "tokens": _mean(scores, "tokens", 0),
        "cost_usd": _mean(scores, "cost_usd", 4),
    }
    return {
        "run": meta["run"],
        "split": meta["split"],
        "meta": meta,
        "runs": statuses,
        "metrics": {field: rate(scores, field) for field, _ in RATES},
        "mean_per_run": per_run,
        "total_cost_usd": round(sum(r.cost_usd for r in records), 4),
        "traced_runs": sum(1 for s in scores if s.trace_id),
    }


def _pct(value: float | None) -> str:
    return "not scored" if value is None else f"{100 * value:.0f}%"


def markdown(report: dict[str, Any]) -> str:
    meta, runs, per_run = report["meta"], report["runs"], report["mean_per_run"]
    scored = runs["finished"]
    where = "on our benchmark, " if report["split"] == "test" else ""
    lines = [
        f"# Evaluation {report['run']}",
        "",
        f"Split **{report['split']}**, {where}{scored} runs scored "
        f"({len(set(c.split('/')[0] for c in meta['cases']))} bundles x {meta['repeats']} "
        f"repeats planned). Replay mode; auto-approval `eval:auto-approve`; long-term memory "
        "writes off.",
        "",
        f"Model `{meta['model']}` (temperature: {meta['temperature']}), commit `{meta['commit']}`, "
        "prompts " + ", ".join(f"{k} {v}" for k, v in meta["prompts"].items()) + ".",
        "",
        f"Not scored: {runs['infra_error']} runs stopped by a model outage, {runs['error']} by an "
        "error.",
        "",
        "| Metric | Value | n |",
        "|---|---|---|",
    ]
    for field, title in RATES:
        value = report["metrics"][field]
        lines.append(f"| {title} | {_pct(value['rate'])} | {value['n']} |")
    lines += [
        "",
        "| Per run (mean) | Value |",
        "|---|---|",
        f"| Steps | {per_run['steps']} |",
        f"| Seconds | {per_run['seconds']} |",
        f"| Tokens | {per_run['tokens']} |",
        f"| Cost (USD) | {per_run['cost_usd']} |",
        "",
        f"Total cost ${report['total_cost_usd']}; {report['traced_runs']} runs traced in Langfuse "
        f"(sample rate {meta['trace_rate']}).",
        "",
        "Notes:",
    ]
    if report["metrics"]["tool_selection_correct"]["n"] == 0:
        lines.append("- Tool selection: not scored, the per-fault tool rule is not approved yet.")
    lines.append(
        "- Approval compliance: a replay sends no execution, so offline this holds by "
        "construction; live runs (7.3) test it."
    )
    lines.append(
        "- Remediation, escalation and no-action read the agent's decision: a replay cannot "
        "execute, so the final outcome of a change proposal is always `escalated`."
    )
    return "\n".join(lines) + "\n"


def to_langfuse(scores: list[Score]) -> int:
    """Each traced run's scores on its trace; returns how many runs got scores."""
    sent = 0
    for s in scores:
        if s.trace_id is None:
            continue
        for field, _ in RATES:
            value = getattr(s, field)
            if value is not None:
                tracing.score(s.trace_id, field, bool(value), f"{s.fault_type} r{s.repeat}")
        tracing.score(s.trace_id, "cost_usd", s.cost_usd)
        tracing.score(s.trace_id, "steps", float(s.steps))
        sent += 1
    tracing.flush()
    return sent


def write_report(run_dir: Path, truth: Truth | None = None, out: Path = REPORTS) -> dict[str, Any]:
    meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
    scores = score_run(run_dir, truth)
    report = summary(scores, latest_records(run_dir), meta)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{meta['run']}.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    (out / f"{meta['run']}.md").write_text(markdown(report), encoding="utf-8")
    sent = to_langfuse(scores)
    logger.info("report %s written; scores on %d Langfuse traces", meta["run"], sent)
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("run_dir", type=Path)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    tracing.configure()
    try:
        write_report(args.run_dir)
    finally:
        tracing.disable()


if __name__ == "__main__":
    main()

"""Paired comparison of two remediation prompt versions (Phase 7.2r).

    uv run python -m incidentpilot.evals.compare evals/runs/<run> [--versions v1 v2]
        [--repeats 1] [--max-cost 0.30]

Only the remediation step is run again, once per version and repeat, on each finished case's saved
state from an evaluation run: the same alert, evidence, diagnosis and runbook hits, and the replay
MCP server for its action catalog. So the two versions differ only in their prompt. Results are
kept in `compare-remediation.jsonl` of the run folder as they come (a second call goes on where
the first stopped); labels are read only after every call has finished.

The report (`evals/reports/compare-remediation-<run>.md` and `.json`) gives each version's
remediation, escalation and no-action correctness, and for remediation the pairs where only one
version is right, with an exact two-sided sign test on them. A new version is kept only if it is at
least as good (docs/SPEC.md 8).
"""

import argparse
import json
import logging
from math import comb
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from incidentpilot.agents.remediation import RemediationAgent
from incidentpilot.agents.tools import McpTools
from incidentpilot.evals.run import BUNDLES, RunRecord
from incidentpilot.evals.score import latest_records
from incidentpilot.harness.audit import MemoryAuditLog
from incidentpilot.harness.policy import CallPolicy
from incidentpilot.llm import LLMSettings, chat_model
from incidentpilot.workflow.settings import WorkflowSettings
from incidentpilot.workflow.state import IncidentState

logger = logging.getLogger(__name__)
FILE = "compare-remediation.jsonl"


class Answer(BaseModel):
    """One remediation answer: the proposal, or None if the agent gave up (it escalates)."""

    bundle_id: str
    repeat: int
    version: str
    proposal: dict[str, Any] | None
    cost_usd: float


def remediation_input(record: RunRecord) -> IncidentState | None:
    """The case's state as the remediation step saw it, or None if it never got there."""
    state = IncidentState.model_validate(record.state)
    if state.diagnosis is None:
        return None
    return state.model_copy(
        update={"proposal": None, "approval_status": None, "approval_comment": None}
    )


def ask_versions(
    records: list[RunRecord],
    versions: list[str],
    repeats: int,
    out: Path,
    max_cost: float,
) -> list[Answer]:
    done = _read(out)
    have = {(a.bundle_id, a.repeat, a.version) for a in done}
    spent = sum(a.cost_usd for a in done)
    model = chat_model(LLMSettings())
    policy = CallPolicy.from_settings(WorkflowSettings())
    for record in records:
        state = remediation_input(record)
        if state is None:
            continue
        for repeat in range(1, repeats + 1):
            for version in versions:
                if (record.bundle_id, repeat, version) in have:
                    continue
                if spent >= max_cost:
                    logger.info("stopping at %.3f USD; run again to go on", spent)
                    return _read(out)
                tools = McpTools.replay(BUNDLES / record.bundle_id)
                agent = RemediationAgent(model, tools, MemoryAuditLog(), policy, version)
                update = agent(state)
                proposal = update.get("proposal")
                answer = Answer(
                    bundle_id=record.bundle_id,
                    repeat=repeat,
                    version=version,
                    proposal=proposal.model_dump(mode="json") if proposal else None,
                    cost_usd=sum(c.cost_usd for c in update["llm_calls"]),
                )
                with out.open("a", encoding="utf-8") as file:
                    file.write(answer.model_dump_json() + "\n")
                spent += answer.cost_usd
                action = proposal.action if proposal else "gave up"
                logger.info("%s %s r%d: %s", record.bundle_id[:8], version, repeat, action)
    return _read(out)


def _read(out: Path) -> list[Answer]:
    if not out.exists():
        return []
    lines = out.read_text(encoding="utf-8").splitlines()
    return [Answer.model_validate_json(line) for line in lines if line]


def sign_test(only_a: int, only_b: int) -> float:
    """Exact two-sided p-value that the two versions are equally good, from the discordant pairs."""
    n = only_a + only_b
    if n == 0:
        return 1.0
    tail = sum(comb(n, k) for k in range(min(only_a, only_b) + 1)) / 2**n
    return min(1.0, 2 * tail)


def compare(records: list[RunRecord], answers: list[Answer], versions: list[str]) -> dict[str, Any]:
    """Score every answer against the labels (read here, after all answers are in)."""
    from incidentpilot.evals.labels import load_truth
    from incidentpilot.evals.score import score

    truth = load_truth()
    by_bundle = {r.bundle_id: r for r in records}
    rows: dict[tuple[str, int, str], Any] = {}
    for answer in answers:
        record = by_bundle[answer.bundle_id]
        state = dict(record.state or {}) | {"proposal": answer.proposal}
        if answer.proposal is None:
            state["outcome"] = "escalated"
        label = truth.labels[answer.bundle_id]
        scored = score(record.model_copy(update={"state": state}), label, truth)
        rows[(answer.bundle_id, answer.repeat, answer.version)] = scored
    result: dict[str, Any] = {"versions": {}, "cases": len(by_bundle)}
    for version in versions:
        mine = [s for (_, _, v), s in rows.items() if v == version]
        n = len(mine) or 1
        result["versions"][version] = {
            "n": len(mine),
            "remediation": sum(s.remediation_correct for s in mine) / n,
            "escalation": sum(s.escalation_correct for s in mine) / n,
            "no_action": sum(s.no_action_correct for s in mine) / n,
            "cost_usd": round(sum(x.cost_usd for x in answers if x.version == version), 4),
        }
    a, b = versions
    pairs = [
        (rows[(bundle, repeat, a)], rows[(bundle, repeat, b)])
        for (bundle, repeat, v) in rows
        if v == a and (bundle, repeat, b) in rows
    ]
    only_a = sum(x.remediation_correct and not y.remediation_correct for x, y in pairs)
    only_b = sum(y.remediation_correct and not x.remediation_correct for x, y in pairs)
    result["pairs"] = {
        "n": len(pairs),
        "both_right": sum(x.remediation_correct and y.remediation_correct for x, y in pairs),
        f"only_{a}": only_a,
        f"only_{b}": only_b,
        "both_wrong": sum(
            not x.remediation_correct and not y.remediation_correct for x, y in pairs
        ),
        "p_value": round(sign_test(only_a, only_b), 4),
    }
    ra, rb = result["versions"][a]["remediation"], result["versions"][b]["remediation"]
    result["verdict"] = f"keep {b}" if rb >= ra else f"return to {a}"
    result["differences"] = [
        {
            "bundle_id": x.bundle_id,
            "fault_type": x.fault_type,
            "repeat": x.repeat,
            "expected": x.expected_action,
            a: x.action,
            b: y.action,
        }
        for x, y in pairs
        if x.remediation_correct != y.remediation_correct
    ]
    return result


def markdown(run: str, result: dict[str, Any], versions: list[str]) -> str:
    a, b = versions
    pairs = result["pairs"]
    lines = [
        f"# Remediation prompt {a} against {b}, paired, on {run}",
        "",
        f"{result['cases']} cases; only the remediation step reran, with the same input for both "
        "versions. Labels were read after every answer was in.",
        "",
        "| Version | n | Remediation | Escalation | No action | Cost (USD) |",
        "|---|---|---|---|---|---|",
    ]
    for v in versions:
        r = result["versions"][v]
        lines.append(
            f"| {v} | {r['n']} | {100 * r['remediation']:.0f}% | {100 * r['escalation']:.0f}% | "
            f"{100 * r['no_action']:.0f}% | {r['cost_usd']} |"
        )
    lines += [
        "",
        f"Pairs: {pairs['n']}; both right {pairs['both_right']}, only {a} {pairs[f'only_{a}']}, "
        f"only {b} {pairs[f'only_{b}']}, both wrong {pairs['both_wrong']}; exact sign test "
        f"p = {pairs['p_value']}.",
        "",
        f"Verdict by the rule (keep the new version only if at least as good): "
        f"**{result['verdict']}**.",
        "",
    ]
    if result["differences"]:
        lines += [f"| Fault | Repeat | Expected | {a} | {b} |", "|---|---|---|---|---|"]
        lines += [
            f"| {d['fault_type']} | {d['repeat']} | {d['expected']} | {d[a]} | {d[b]} |"
            for d in result["differences"]
        ]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--versions", nargs=2, default=["v1", "v2"])
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--max-cost", type=float, default=0.30)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    for noisy in (
        "httpx",
        "httpx2",
        "mcp",
        "mcp_servers",
        "incidentpilot.harness",
        "incidentpilot.agents.tools",
    ):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    records = [r for r in latest_records(args.run_dir) if r.status == "finished"]
    out = args.run_dir / FILE
    answers = ask_versions(records, args.versions, args.repeats, out, args.max_cost)
    wanted = sum(1 for r in records if remediation_input(r)) * args.repeats * 2
    if len(answers) < wanted:
        logger.info("%d of %d answers in; run again to go on", len(answers), wanted)
        return
    result = compare(records, answers, args.versions)
    from incidentpilot.evals.report import REPORTS

    name = f"compare-remediation-{args.run_dir.name}"
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / f"{name}.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    text = markdown(args.run_dir.name, result, args.versions)
    (REPORTS / f"{name}.md").write_text(text, encoding="utf-8")
    logger.info("%s: %s", name, result["verdict"])


if __name__ == "__main__":
    main()

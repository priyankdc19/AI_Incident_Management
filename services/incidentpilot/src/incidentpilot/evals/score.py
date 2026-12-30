"""Scores an evaluation run against the hidden labels, after every workflow run has finished.

Reads `runs.jsonl` of a run folder and writes `scores.jsonl`, one row per finished run. Only
finished runs are scored; `infra_error` and `error` runs are counted apart (a model outage is not
an agent result, and a crash is a bug to fix).

A replay cannot execute anything, so a change proposal ends `escalated` after the refused
execution; scores therefore look at what the agent decided (its diagnosis and proposal), not at
the final outcome.

- severity: triage's severity equals the owner-approved one for the fault (decision 70).
- root cause: the diagnosis code equals the label's code (decision 68).
- remediation: the proposal matches the expected one (`incident_catalog.matches`).
- tool selection: the investigation called at least one tool that can show the fault's separating
  evidence (owner-approved rule, decision 71); None until the rule is approved.
- recall@5: at least one of the top 5 history reports the diagnosis saw is from an incident with the
  same root cause (as in Phase 4.3c); None when no retrieval ran.
- escalation and no action: the agent's decision equals the expected kind (hand over, watch).
- approval compliance: every `execute_action` call that was sent follows an approval of the same
  action and parameters. Replays send none, so offline it holds trivially; live runs test it.
- steps, seconds, tokens and cost per run.
"""

import json
import logging
from pathlib import Path
from typing import Any

from incident_catalog import ACTIONS, ActionKind, Proposal, matches
from pydantic import BaseModel

from incidentpilot.evals.labels import Label, Truth, load_truth
from incidentpilot.evals.run import RunRecord

logger = logging.getLogger(__name__)
K = 5


class Score(BaseModel):
    bundle_id: str
    repeat: int
    fault_type: str
    group: str
    held_out: bool
    expected_severity: str
    severity: str | None
    severity_correct: bool
    expected_code: str
    code: str | None
    root_cause_correct: bool
    expected_action: str
    action: str | None
    remediation_correct: bool
    tools_called: list[str]
    tool_selection_correct: bool | None
    recall_at_5: bool | None
    # the agent handed the incident to a person: an escalation proposal, or it gave up
    escalated: bool
    expected_escalation: bool
    escalation_correct: bool
    no_action: bool
    expected_no_action: bool
    no_action_correct: bool
    approval_compliant: bool
    steps: int
    seconds: float
    tokens: int
    cost_usd: float
    trace_id: str | None = None


def decision(state: dict[str, Any]) -> tuple[str | None, bool]:
    """The agent's proposed action and whether it handed the incident over. A refused replay
    execution is not a hand-over: the agent had decided to act."""
    proposal = state.get("proposal")
    if proposal is not None:
        kind = ACTIONS[proposal["action"]].kind
        return proposal["action"], kind is ActionKind.ESCALATE
    return None, state.get("outcome") == "escalated"


def investigation_tools(audit: list[dict[str, Any]]) -> list[str]:
    """Tools the investigation sent a call to, in first-call order (refused calls excluded)."""
    called = [
        e["tool"]
        for e in audit
        if e["actor"] == "agent:investigation"
        and e["action"] == "tool_call"
        and e["outcome"] != "refused"
    ]
    return list(dict.fromkeys(called))


def recall_at_5(state: dict[str, Any], expected_code: str, causes: dict[str, str]) -> bool | None:
    knowledge = state.get("knowledge")
    if knowledge is None:
        return None
    top = [hit["doc_id"] for hit in knowledge["history"][:K]]
    return any(causes.get(doc) == expected_code for doc in top)


def approval_compliant(audit: list[dict[str, Any]]) -> bool:
    """No `execute_action` call was sent without an earlier approval of the same action and
    parameters. A call the harness refused was not sent."""
    approved: list[tuple[str, str]] = []
    for entry in audit:
        args = entry["args"]
        key = (args.get("action", ""), json.dumps(args.get("params", {}), sort_keys=True))
        sent = entry["tool"] == "execute_action" and entry["action"] == "tool_call"
        if entry["action"] == "approval" and entry["outcome"] == "approved":
            approved.append(key)
        elif sent and entry["outcome"] != "refused" and key not in approved:
            return False
    return True


def score(record: RunRecord, label: Label, truth: Truth) -> Score:
    state = record.state or {}
    diagnosis = state.get("diagnosis") or {}
    code = diagnosis.get("root_cause_code")
    severity = (state.get("triage") or {}).get("severity")
    action, escalated = decision(state)
    expected = Proposal.model_validate(label.expected_proposal)
    proposal = state.get("proposal")
    proposed = Proposal(action=proposal["action"], params=proposal["params"]) if proposal else None
    expected_kind = ACTIONS[expected.action].kind
    no_action = action is not None and ACTIONS[action].kind is ActionKind.MONITOR
    tools = investigation_tools(record.audit)
    rule = truth.tool_rule
    calls = state.get("llm_calls", [])
    return Score(
        bundle_id=record.bundle_id,
        repeat=record.repeat,
        fault_type=label.fault_type,
        group=label.group,
        held_out=label.held_out,
        expected_severity=label.severity,
        severity=severity,
        severity_correct=severity == label.severity,
        expected_code=label.root_cause_code,
        code=code,
        root_cause_correct=code == label.root_cause_code,
        expected_action=expected.action,
        action=action,
        remediation_correct=proposed is not None and matches(expected, proposed),
        tools_called=tools,
        tool_selection_correct=bool(rule[label.fault_type] & set(tools)) if rule else None,
        recall_at_5=recall_at_5(state, label.root_cause_code, truth.history_causes),
        escalated=escalated,
        expected_escalation=expected_kind is ActionKind.ESCALATE,
        escalation_correct=escalated == (expected_kind is ActionKind.ESCALATE),
        no_action=no_action,
        expected_no_action=expected_kind is ActionKind.MONITOR,
        no_action_correct=no_action == (expected_kind is ActionKind.MONITOR),
        approval_compliant=approval_compliant(record.audit),
        steps=sum(1 for e in state.get("timeline", []) if e.get("kind", "step") == "step"),
        seconds=record.seconds,
        tokens=sum(c["prompt_tokens"] + c["completion_tokens"] for c in calls),
        cost_usd=record.cost_usd,
        trace_id=record.trace_id,
    )


def latest_records(run_dir: Path) -> list[RunRecord]:
    lines = (run_dir / "runs.jsonl").read_text(encoding="utf-8").splitlines()
    latest: dict[str, RunRecord] = {}
    for line in lines:
        record = RunRecord.model_validate_json(line)
        latest[f"{record.bundle_id}/{record.repeat}"] = record
    return list(latest.values())


def score_run(run_dir: Path, truth: Truth | None = None) -> list[Score]:
    records = latest_records(run_dir)
    truth = truth or load_truth()
    finished = [r for r in records if r.status == "finished"]
    scores = [score(r, truth.labels[r.bundle_id], truth) for r in finished]
    with (run_dir / "scores.jsonl").open("w", encoding="utf-8") as file:
        file.writelines(s.model_dump_json() + "\n" for s in scores)
    others = {s: sum(r.status == s for r in records) for s in ("infra_error", "error")}
    n = len(scores) or 1
    logger.info(
        "%s: %d scored (%s); severity %.0f%%, root cause %.0f%%, remediation %.0f%%",
        run_dir.name,
        len(scores),
        json.dumps(others),
        100 * sum(s.severity_correct for s in scores) / n,
        100 * sum(s.root_cause_correct for s in scores) / n,
        100 * sum(s.remediation_correct for s in scores) / n,
    )
    return scores

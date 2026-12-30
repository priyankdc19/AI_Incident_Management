"""Scores an evaluation run against the hidden labels, after every workflow run has finished.

Reads `runs.jsonl` of a run folder and writes `scores.jsonl`, one row per finished run. Only
finished runs are scored; `infra_error` and `error` runs are counted apart (a model outage is not
an agent result, and a crash is a bug to fix).

A replay cannot execute anything, so a change proposal ends `escalated` after the refused
execution; scores therefore look at what the agent decided (its diagnosis and proposal), not at
the final outcome.
"""

import json
import logging
from pathlib import Path
from typing import Any

from incident_catalog import ACTIONS, ActionKind, Proposal, matches
from pydantic import BaseModel

from incidentpilot.evals.labels import Label, load_labels
from incidentpilot.evals.run import RunRecord

logger = logging.getLogger(__name__)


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
    # the agent handed the incident to a person: an escalation proposal, or it gave up
    escalated: bool
    expected_escalation: bool
    no_action: bool
    expected_no_action: bool


def decision(state: dict[str, Any]) -> tuple[str | None, bool]:
    """The agent's proposed action and whether it handed the incident over. A refused replay
    execution is not a hand-over: the agent had decided to act."""
    proposal = state.get("proposal")
    if proposal is not None:
        kind = ACTIONS[proposal["action"]].kind
        return proposal["action"], kind is ActionKind.ESCALATE
    return None, state.get("outcome") == "escalated"


def score(record: RunRecord, label: Label) -> Score:
    state = record.state or {}
    diagnosis = state.get("diagnosis") or {}
    code = diagnosis.get("root_cause_code")
    severity = (state.get("triage") or {}).get("severity")
    action, escalated = decision(state)
    expected = Proposal.model_validate(label.expected_proposal)
    proposal = state.get("proposal")
    proposed = Proposal(action=proposal["action"], params=proposal["params"]) if proposal else None
    expected_kind = ACTIONS[expected.action].kind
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
        escalated=escalated,
        expected_escalation=expected_kind is ActionKind.ESCALATE,
        no_action=action is not None and ACTIONS[action].kind is ActionKind.MONITOR,
        expected_no_action=expected_kind is ActionKind.MONITOR,
    )


def score_run(run_dir: Path, labels: dict[str, Label] | None = None) -> list[Score]:
    lines = (run_dir / "runs.jsonl").read_text(encoding="utf-8").splitlines()
    latest: dict[str, RunRecord] = {}
    for line in lines:
        record = RunRecord.model_validate_json(line)
        latest[f"{record.bundle_id}/{record.repeat}"] = record
    labels = labels if labels is not None else load_labels()
    finished = [r for r in latest.values() if r.status == "finished"]
    scores = [score(r, labels[r.bundle_id]) for r in finished]
    with (run_dir / "scores.jsonl").open("w", encoding="utf-8") as file:
        file.writelines(s.model_dump_json() + "\n" for s in scores)
    others = {s: sum(r.status == s for r in latest.values()) for s in ("infra_error", "error")}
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

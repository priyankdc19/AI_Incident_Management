"""The approval step: the workflow stops here until a person decides on the proposal.

The step opens an approval record bound to the incident, the action, its parameters and the
proposal version, with an expiry (`harness.approvals`). `interrupt` then saves the run in the
checkpoint and ends `invoke`; the run continues when it is invoked again with
`Command(resume=<decision>)`. On resume LangGraph runs this step again from the top: opening the
record finds the same one, and nothing else is written before the decision arrives.
"""

from datetime import timedelta
from typing import Any

from langgraph.types import interrupt

from incidentpilot.harness.approvals import Approval, Approvals, Clock, decide, new_approval
from incidentpilot.harness.audit import AuditEntry, AuditLog, Outcome
from incidentpilot.workflow.state import (
    ApprovalDecision,
    ApprovalStatus,
    IncidentState,
    TimelineEvent,
)

AUTO = "eval:auto-approve"
# the record statuses a decision can leave (`consumed` comes later, at execution)
IN_STATE: dict[str, ApprovalStatus] = {
    "approved": "approved",
    "rejected": "rejected",
    "revision_requested": "revision_requested",
    "expired": "expired",
}


def request(state: IncidentState, approval: Approval) -> dict[str, Any]:
    """What the approver is shown: the proposal, the diagnosis and any flagged evidence."""
    if state.proposal is None or state.diagnosis is None:
        raise ValueError("approval needs a diagnosis and a proposal")
    return {
        "approval_id": approval.approval_id,
        "expires_at": approval.expires_at.isoformat(),
        "incident_id": state.incident_id,
        "alert": state.alert.name,
        "service": state.alert.service,
        "proposal": state.proposal.model_dump(),
        "root_cause": state.diagnosis.root_cause,
        "root_cause_code": state.diagnosis.root_cause_code,
        "confidence": state.diagnosis.confidence,
        "flagged_evidence": {e.id: e.flags for e in state.evidence if e.flags},
    }


class ApprovalStep:
    def __init__(
        self,
        approvals: Approvals,
        audit: AuditLog,
        clock: Clock,
        ttl: timedelta,
        eval_auto_approve: bool = False,
    ) -> None:
        self.approvals, self.audit, self.clock, self.ttl = approvals, audit, clock, ttl
        self.eval_auto_approve = eval_auto_approve

    def __call__(self, state: IncidentState) -> dict[str, Any]:
        if state.proposal is None:
            raise ValueError("approval needs a proposal")
        now = self.clock()
        opened = new_approval(state.incident_id, state.proposal, now, self.ttl)
        shown = request(state, opened)
        approval = self.approvals.open(opened.model_copy(update={"request": shown}))
        shown = request(state, approval)
        if self.eval_auto_approve and state.source == "replay":
            answer = ApprovalDecision(approval_id=approval.approval_id, decision="approve", by=AUTO)
        else:
            answer = ApprovalDecision.model_validate(interrupt(shown))
        actor = AUTO if answer.by == AUTO else f"person:{answer.by}"
        args = {"action": approval.action, "params": approval.params}
        if answer.approval_id != approval.approval_id:
            reason = f"the decision was for {answer.approval_id}, not {approval.approval_id}"
            self._record(actor, "refused", args, approval, reason)
            return {
                "approval_id": approval.approval_id,
                "escalation_reason": reason,
                "timeline": [TimelineEvent(node="approval", note=f"refused: {reason}")],
            }
        decided = decide(approval, answer, self.clock())
        self.approvals.save(decided)
        status = IN_STATE.get(decided.status)
        if status is None:
            raise ValueError(f"approval {decided.approval_id} is {decided.status}")
        self._record(actor, status, args, decided, decided.comment or "")
        return {
            "approval_id": decided.approval_id,
            "approval_status": status,
            "approval_by": decided.decided_by,
            "approval_comment": decided.comment,
        }

    def _record(
        self,
        actor: str,
        outcome: Outcome,
        args: dict[str, Any],
        approval: Approval,
        comment: str,
    ) -> None:
        self.audit.record(
            AuditEntry(
                actor=actor,
                action="approval",
                outcome=outcome,
                tool="execute_action",
                args=args,
                result={
                    "approval_id": approval.approval_id,
                    "version": approval.proposal_version,
                    "comment": comment,
                },
            )
        )

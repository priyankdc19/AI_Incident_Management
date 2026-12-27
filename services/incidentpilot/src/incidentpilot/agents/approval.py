"""The approval step: the workflow stops here until a person decides on the proposal.

`interrupt` saves the run in the checkpoint and ends `invoke`; the run continues when it is invoked
again with `Command(resume=<decision>)`. On resume LangGraph runs this step again from the top, so
nothing is written before the decision arrives.
"""

from typing import Any

from langgraph.types import interrupt

from incidentpilot.harness.audit import AuditEntry, AuditLog
from incidentpilot.workflow.state import ApprovalDecision, ApprovalStatus, IncidentState

STATUS: dict[str, ApprovalStatus] = {
    "approve": "approved",
    "reject": "rejected",
    "request_revision": "revision_requested",
}
AUTO = "eval:auto-approve"


def request(state: IncidentState) -> dict[str, Any]:
    """What the approver is shown: the proposal, the diagnosis and any flagged evidence."""
    if state.proposal is None or state.diagnosis is None:
        raise ValueError("approval needs a diagnosis and a proposal")
    return {
        "incident_id": state.incident_id,
        "alert": state.alert.name,
        "service": state.alert.service,
        "proposal": state.proposal.model_dump(),
        "root_cause": state.diagnosis.root_cause,
        "confidence": state.diagnosis.confidence,
        "flagged_evidence": {e.id: e.flags for e in state.evidence if e.flags},
    }


class ApprovalStep:
    def __init__(self, audit: AuditLog, eval_auto_approve: bool = False) -> None:
        self.audit, self.eval_auto_approve = audit, eval_auto_approve

    def __call__(self, state: IncidentState) -> dict[str, Any]:
        shown = request(state)
        if self.eval_auto_approve and state.source == "replay":
            decision = ApprovalDecision(decision="approve", by=AUTO)
        else:
            decision = ApprovalDecision.model_validate(interrupt(shown))
        status = STATUS[decision.decision]
        proposal = shown["proposal"]
        self.audit.record(
            AuditEntry(
                actor=AUTO if decision.by == AUTO else f"person:{decision.by}",
                action="approval",
                outcome=status,
                tool="execute_action",
                args={"action": proposal["action"], "params": proposal["params"]},
                result={"version": proposal["version"], "comment": decision.comment},
            )
        )
        return {
            "approval_status": status,
            "approval_by": decision.by,
            "approval_comment": decision.comment or None,
        }

"""The execute step: runs the approved action through the harness on the remediation server.

Only this step may call `execute_action` (the allowlist). Before anything is sent the approval
record is checked again: approved, not expired, and bound to this incident, action, parameters and
proposal version. Then a token is signed from the record (`incident_catalog.approval_token`); the
remediation server verifies it itself and runs each approval at most once, and the record becomes
`consumed`. A replay recording has nothing to act on, so in replay nothing is sent.
"""

from typing import Any

from incident_catalog.approval_token import Grant, sign

from incidentpilot.harness.approvals import Approval, Approvals, Clock
from incidentpilot.harness.audit import AuditEntry, AuditLog
from incidentpilot.harness.gate import StepTools, Tools
from incidentpilot.harness.policy import CallPolicy
from incidentpilot.workflow.state import IncidentState, TimelineEvent


def _stop(reason: str) -> dict[str, Any]:
    return {"escalation_reason": reason, "timeline": [TimelineEvent(node="execute", note=reason)]}


class ExecutionAgent:
    def __init__(
        self,
        tools: Tools,
        audit: AuditLog,
        approvals: Approvals,
        clock: Clock,
        signing_key: str,
        policy: CallPolicy | None = None,
    ) -> None:
        self.tools = StepTools(tools, "execution", audit, policy)
        self.audit, self.approvals, self.clock = audit, approvals, clock
        self.signing_key = signing_key

    def __call__(self, state: IncidentState) -> dict[str, Any]:
        proposal = state.proposal
        if proposal is None or state.approval_status != "approved":
            raise ValueError("execute runs only after an approved proposal")
        if self.tools.mode == "replay":
            note = "replay: a recording cannot be changed, nothing was executed"
            return {"timeline": [TimelineEvent(node="execute", note=note)]}
        args: dict[str, Any] = {"action": proposal.action, "params": proposal.params}
        approval = self.approvals.get(state.approval_id or "")
        problem = (
            approval.problem(state.incident_id, proposal, self.clock())
            if approval
            else f"no approval record {state.approval_id}"
        )
        if approval is None or problem:
            self.audit.record(
                AuditEntry(
                    actor="agent:execution",
                    action="tool_call",
                    outcome="refused",
                    tool="execute_action",
                    args=args,
                    result={"error": problem},
                )
            )
            return _stop(f"execution refused: {problem}")
        args["approval_token"] = sign(_grant(approval), self.signing_key)
        try:
            result = self.tools.call("execute_action", args)
        finally:
            # once sent, the approval is used up whatever the answer: after a timeout the
            # server may have run it, and a new attempt needs a new approval
            self.approvals.save(approval.model_copy(update={"status": "consumed"}))
        if not result.ok:
            return _stop(f"execution failed: {result.data.get('error', result.data)}")
        if not result.data.get("succeeded"):
            code, answer = result.data.get("status_code"), result.data.get("response")
            return _stop(f"execution failed: the target answered {code}: {answer}")
        again = " (already run for this approval; nothing was run again)"
        note = f"executed {proposal.action} {proposal.params}"
        note += again if result.data.get("replayed") else ""
        return {"timeline": [TimelineEvent(node="execute", note=note)]}


def _grant(approval: Approval) -> Grant:
    return Grant(
        approval_id=approval.approval_id,
        incident_id=approval.incident_id,
        action=approval.action,
        params=approval.params,
        proposal_version=approval.proposal_version,
        expires_at=approval.expires_at.isoformat(),
    )

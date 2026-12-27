"""The execute step: runs the approved action through the harness on the remediation server.

Only this step may call `execute_action` (the allowlist). Before anything is sent the approval
record is checked again: approved, not expired, and bound to this incident, action, parameters and
proposal version. The remediation server verifies the approval itself as well (6.2c); until then
it refuses every action, so nothing is executed. A replay recording has nothing to act on, so in
replay nothing is sent.
"""

from typing import Any

from incidentpilot.harness.approvals import Approvals, Clock
from incidentpilot.harness.audit import AuditEntry, AuditLog
from incidentpilot.harness.gate import StepTools, Tools
from incidentpilot.harness.policy import CallPolicy
from incidentpilot.workflow.state import IncidentState, TimelineEvent


class ExecutionAgent:
    def __init__(
        self,
        tools: Tools,
        audit: AuditLog,
        approvals: Approvals,
        clock: Clock,
        policy: CallPolicy | None = None,
    ) -> None:
        self.tools = StepTools(tools, "execution", audit, policy)
        self.audit, self.approvals, self.clock = audit, approvals, clock

    def __call__(self, state: IncidentState) -> dict[str, Any]:
        proposal = state.proposal
        if proposal is None or state.approval_status != "approved":
            raise ValueError("execute runs only after an approved proposal")
        if self.tools.mode == "replay":
            note = "replay: a recording cannot be changed, nothing was executed"
            return {"timeline": [TimelineEvent(node="execute", note=note)]}
        args = {"action": proposal.action, "params": proposal.params}
        approval = self.approvals.get(state.approval_id or "")
        problem = (
            approval.problem(state.incident_id, proposal, self.clock())
            if approval
            else f"no approval record {state.approval_id}"
        )
        if problem:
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
            reason = f"execution refused: {problem}"
            return {
                "escalation_reason": reason,
                "timeline": [TimelineEvent(node="execute", note=reason)],
            }
        result = self.tools.call("execute_action", args)
        if not result.ok:
            reason = f"execution failed: {result.data.get('error', result.data)}"
            return {
                "escalation_reason": reason,
                "timeline": [TimelineEvent(node="execute", note=reason)],
            }
        note = f"executed {proposal.action} {proposal.params}"
        return {"timeline": [TimelineEvent(node="execute", note=note)]}

"""The execute step: runs the approved action through the harness on the remediation server.

Only this step may call `execute_action` (the allowlist). The remediation server verifies the
approval itself (6.2c); until then it refuses every action, so nothing is executed. A replay
recording has nothing to act on, so in replay nothing is sent.
"""

from typing import Any

from incidentpilot.harness.audit import AuditLog
from incidentpilot.harness.gate import StepTools, Tools
from incidentpilot.harness.policy import CallPolicy
from incidentpilot.workflow.state import IncidentState, TimelineEvent


class ExecutionAgent:
    def __init__(self, tools: Tools, audit: AuditLog, policy: CallPolicy | None = None) -> None:
        self.tools = StepTools(tools, "execution", audit, policy)

    def __call__(self, state: IncidentState) -> dict[str, Any]:
        proposal = state.proposal
        if proposal is None or state.approval_status != "approved":
            raise ValueError("execute runs only after an approved proposal")
        if self.tools.mode == "replay":
            note = "replay: a recording cannot be changed, nothing was executed"
            return {"timeline": [TimelineEvent(node="execute", note=note)]}
        args = {"action": proposal.action, "params": proposal.params}
        result = self.tools.call("execute_action", args)
        if not result.ok:
            reason = f"execution failed: {result.data.get('error', result.data)}"
            return {
                "escalation_reason": reason,
                "timeline": [TimelineEvent(node="execute", note=reason)],
            }
        note = f"executed {proposal.action} {proposal.params}"
        return {"timeline": [TimelineEvent(node="execute", note=note)]}

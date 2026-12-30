"""Remediation: one action from the catalog. The catalog comes from the remediation MCP server's
`list_actions` (its only allowed tool) and sits in the fixed prompt part; anything outside it fails
validation and is sent back once, then escalated."""

from typing import Any

from langchain_core.language_models import BaseChatModel

from incidentpilot.agents.common import alert_block, evidence_block, gave_up
from incidentpilot.agents.prompting import compact, fence, system_prompt
from incidentpilot.agents.structured import ask
from incidentpilot.harness.audit import AuditLog
from incidentpilot.harness.gate import StepTools, Tools
from incidentpilot.harness.policy import CallPolicy
from incidentpilot.workflow.state import IncidentState, RemediationProposal

VERSION = "v2"


class RemediationAgent:
    def __init__(
        self,
        model: BaseChatModel,
        tools: Tools,
        audit: AuditLog,
        policy: CallPolicy | None = None,
        version: str = VERSION,
    ) -> None:
        # `version`: another prompt version, for a paired comparison (7.2r)
        self.model, self.version = model, version
        gate = StepTools(tools, "remediation", audit, policy)
        gate.specs()
        catalog = gate.call("list_actions", {})
        if not catalog.ok:
            raise RuntimeError(f"list_actions failed: {catalog.data}")
        self.system = (
            system_prompt("remediation", version, RemediationProposal)
            + "\n\n## Action catalog\n"
            + compact(catalog.data)
        )

    def __call__(self, state: IncidentState) -> dict[str, Any]:
        if state.diagnosis is None:
            raise ValueError("remediation runs only after a diagnosis")
        parts = [alert_block(state), evidence_block(state.evidence)]
        diagnosis = state.diagnosis.model_dump(exclude={"next_checks", "enough_evidence"})
        parts.append("## Diagnosis\n" + fence("diagnosis", compact(diagnosis)))
        if state.knowledge is not None and state.knowledge.runbook:
            rows = [f"[{h.citation}] {h.snippet}" for h in state.knowledge.runbook]
            parts.append("## Runbook steps\n" + fence("runbook", "\n\n".join(rows)))
        if state.approval_status == "revision_requested" and state.proposal is not None:
            earlier = compact(state.proposal.model_dump())
            asked = state.approval_comment or "(no comment)"
            parts.append(
                "## The approver asked for a revision of this proposal\n"
                + fence("proposal", earlier)
                + "\n"
                + fence("approver", asked)
            )
        user = "\n\n".join(parts)
        answer = ask(
            self.model, "remediation", self.version, self.system, user, RemediationProposal
        )
        if answer.value is None:
            reason = gave_up("remediation", answer.problems)
            return {"llm_calls": answer.calls, "escalation_reason": reason}
        # the version is counted here, never by the model: an approval is bound to it (6.2b)
        version = state.proposal.version + 1 if state.proposal else 1
        proposal = answer.value.model_copy(update={"version": version})
        return {"llm_calls": answer.calls, "proposal": proposal}

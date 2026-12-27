"""Verification: fresh measurements after the proposal, judged by the model. In replay there is
nothing after the recording, so recovery is reported as not observed and no model is called.
"""

from typing import Any

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, Field

from incidentpilot.agents.common import alert_block, gave_up
from incidentpilot.agents.prompting import compact, fence, system_prompt
from incidentpilot.agents.structured import ask
from incidentpilot.harness.audit import AuditLog
from incidentpilot.harness.gate import StepTools, Tools
from incidentpilot.harness.injection import flag_events
from incidentpilot.harness.policy import CallPolicy
from incidentpilot.workflow.state import Evidence, IncidentState, Verification

VERSION = "v1"


class Judgement(BaseModel):
    recovered: bool
    summary: str
    evidence_ids: list[str] = Field(default_factory=list)


class VerificationAgent:
    def __init__(
        self,
        model: BaseChatModel,
        tools: Tools,
        audit: AuditLog,
        policy: CallPolicy | None = None,
    ) -> None:
        self.model, self.tools = model, StepTools(tools, "verification", audit, policy)
        self.system = system_prompt("verification", VERSION, Judgement)
        if self.tools.mode == "live":
            self.tools.specs()

    def __call__(self, state: IncidentState) -> dict[str, Any]:
        if self.tools.mode == "replay":
            summary = "replay: the recording ends at the alert, so recovery cannot be observed"
            return {"verification": Verification(recovered=False, observed=False, summary=summary)}
        fresh = []
        checks = [
            ("get_active_alerts", {}),
            ("get_service_metrics", {"service": state.alert.service}),
        ]
        for number, (tool, args) in enumerate(checks, start=len(state.evidence) + 1):
            result = self.tools.call(tool, args)
            fresh.append(
                Evidence(
                    id=f"ev-{number}",
                    tool=tool,
                    args=args,
                    ok=result.ok,
                    summary=f"verification: {tool}",
                    data=result.data,
                    flags=list(result.flags),
                )
            )
        proposal = state.proposal.model_dump() if state.proposal else {}
        parts = [
            alert_block(state),
            "## Proposal\n" + fence("proposal", compact(proposal)),
            "## Fresh measurements\n"
            + "\n".join(f"{e.id}\n" + fence(e.tool, compact(e.data)) for e in fresh),
        ]
        known = {e.id for e in fresh}

        def check(judgement: Judgement) -> list[str]:
            return [
                f"evidence id {i} does not exist" for i in judgement.evidence_ids if i not in known
            ]

        answer = ask(
            self.model, "verification", VERSION, self.system, "\n\n".join(parts), Judgement, check
        )
        if answer.value is None:
            verification = Verification(
                recovered=False, summary=gave_up("verification", answer.problems)
            )
        else:
            verification = Verification(**answer.value.model_dump())
        update: dict[str, Any] = {
            "evidence": fresh,
            "verification": verification,
            "llm_calls": answer.calls,
        }
        timeline = flag_events("verify", fresh)
        if timeline:
            update["timeline"] = timeline
        return update

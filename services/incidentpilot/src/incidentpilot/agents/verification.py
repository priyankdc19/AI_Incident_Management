"""Verification: fresh measurements after the proposal, judged by the model. In replay there is
nothing after the recording, so recovery is reported as not observed and no model is called.

Live, the incident's alert is computed over a window of minutes, so it cannot clear the moment a
fix lands. Verification first waits for it to stop firing (checked every `poll_s`, at most
`wait_s`), then measures and judges (decision 63).
"""

import time
from collections.abc import Callable
from typing import Any

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, Field

from incidentpilot.agents.common import alert_block, gave_up
from incidentpilot.agents.prompting import compact, fence, system_prompt
from incidentpilot.agents.structured import ask
from incidentpilot.agents.tools import ToolResult
from incidentpilot.harness.audit import AuditLog
from incidentpilot.harness.gate import StepTools, Tools
from incidentpilot.harness.injection import flag_events
from incidentpilot.harness.policy import CallPolicy
from incidentpilot.workflow.state import Evidence, IncidentState, Verification

VERSION = "v2"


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
        wait_s: float = 0.0,
        poll_s: float = 30.0,
        sleep: Callable[[float], None] = time.sleep,
        version: str = VERSION,
    ) -> None:
        self.model, self.tools = model, StepTools(tools, "verification", audit, policy)
        self.wait_s, self.poll_s, self.sleep = wait_s, poll_s, sleep
        # `version`: another prompt version, for a paired comparison (7.2r)
        self.version = version
        self.system = system_prompt("verification", version, Judgement)
        if self.tools.mode == "live":
            self.tools.specs()

    def __call__(self, state: IncidentState) -> dict[str, Any]:
        if self.tools.mode == "replay":
            summary = "replay: the recording ends at the alert, so recovery cannot be observed"
            return {"verification": Verification(recovered=False, observed=False, summary=summary)}
        alerts, waited = self._alerts_after_wait(state.alert.name)
        fresh = []
        results = [
            ("get_active_alerts", {}, alerts),
            ("get_service_metrics", {"service": state.alert.service}, None),
        ]
        for number, (tool, args, result) in enumerate(results, start=len(state.evidence) + 1):
            result = result or self.tools.call(tool, args)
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
            f"Measured {waited:.0f} s after the proposal.",
            "## Fresh measurements\n"
            + "\n".join(f"{e.id}\n" + fence(e.tool, compact(e.data)) for e in fresh),
        ]
        known = {e.id for e in fresh}

        def check(judgement: Judgement) -> list[str]:
            return [
                f"evidence id {i} does not exist" for i in judgement.evidence_ids if i not in known
            ]

        answer = ask(
            self.model,
            "verification",
            self.version,
            self.system,
            "\n\n".join(parts),
            Judgement,
            check,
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

    def _alerts_after_wait(self, name: str) -> tuple[ToolResult, float]:
        """The active alerts once `name` no longer fires, or when the wait is over."""
        waited = 0.0
        while True:
            result = self.tools.call("get_active_alerts", {})
            firing = result.ok and any(
                a.get("name") == name and a.get("state") == "firing"
                for a in result.data.get("alerts", [])
            )
            if not firing or waited >= self.wait_s:
                return result, waited
            self.sleep(self.poll_s)
            waited += self.poll_s

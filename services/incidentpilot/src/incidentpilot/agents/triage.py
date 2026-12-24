"""Triage: severity and the user-facing signal, from the alert alone. No tools."""

from typing import Any

from langchain_core.language_models import BaseChatModel

from incidentpilot.agents.common import alert_block, gave_up
from incidentpilot.agents.prompting import system_prompt
from incidentpilot.agents.structured import ask
from incidentpilot.workflow.state import IncidentState, Triage

VERSION = "v1"


class TriageAgent:
    def __init__(self, model: BaseChatModel) -> None:
        self.model = model
        self.system = system_prompt("triage", VERSION, Triage)

    def __call__(self, state: IncidentState) -> dict[str, Any]:
        answer = ask(self.model, "triage", VERSION, self.system, alert_block(state), Triage)
        if answer.value is None:
            return {
                "llm_calls": answer.calls,
                "escalation_reason": gave_up("triage", answer.problems),
            }
        return {"llm_calls": answer.calls, "triage": answer.value}

"""Per-incident limits: workflow steps, and the token and cost budget.

A step is one run of a workflow step (triage, an investigation round, knowledge, diagnose, propose,
approval, execute, verify). The longest legitimate incident takes 14 (three investigation rounds),
so the step limit of 15 only stops runaway loops; tool calls stay bounded per round and by the
budget. A breach stops the run before the next step and hands the incident to a person; Phase 6.4
turns this into a pause that a person can continue (decision 51).
"""

from dataclasses import dataclass

from incidentpilot.workflow.settings import WorkflowSettings
from incidentpilot.workflow.state import IncidentState, LLMCall

STEPS = frozenset(
    {
        "triage",
        "investigate",
        "retrieve_knowledge",
        "diagnose",
        "propose_remediation",
        "approval",
        "execute",
        "verify",
    }
)


@dataclass(frozen=True)
class Limits:
    max_steps: int = 15
    max_tokens: int = 300_000
    max_cost_usd: float = 0.05

    @classmethod
    def from_settings(cls, settings: WorkflowSettings) -> "Limits":
        return cls(
            settings.harness_max_steps, settings.harness_max_tokens, settings.harness_max_cost_usd
        )

    def budget_breach(self, calls: list[LLMCall]) -> str | None:
        tokens = sum(c.prompt_tokens + c.completion_tokens for c in calls)
        cost = sum(c.cost_usd for c in calls)
        if tokens >= self.max_tokens:
            return f"token budget reached: {tokens} of {self.max_tokens}"
        if cost >= self.max_cost_usd:
            return f"cost budget reached: ${cost:.4f} of ${self.max_cost_usd:.2f}"
        return None

    def breach(self, state: IncidentState) -> str | None:
        steps = sum(e.node in STEPS for e in state.timeline)
        if steps >= self.max_steps:
            return f"step limit reached: {steps} of {self.max_steps}"
        return self.budget_breach(state.llm_calls)

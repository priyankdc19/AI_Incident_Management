"""Knowledge: the Phase 4 agentic retrieval over runbooks and past incidents, fed the evidence
notes."""

from typing import Any

from incidentpilot.knowledge.retrieve import PROMPT_VERSIONS, IncidentContext, Retriever
from incidentpilot.workflow.state import IncidentState, LLMCall

VERSION = "+".join(f"{name}-{v}" for name, v in PROMPT_VERSIONS.items())


class KnowledgeAgent:
    def __init__(self, retriever: Retriever, model: str) -> None:
        self.retriever, self.model = retriever, model

    def __call__(self, state: IncidentState) -> dict[str, Any]:
        context = IncidentContext(
            alert=state.alert.name,
            service=state.alert.service,
            summary=state.alert.summary,
            evidence=[e.summary for e in state.evidence],
        )
        knowledge = self.retriever.retrieve(context, "agentic")
        u = knowledge.usage
        call = LLMCall(
            agent="knowledge",
            prompt_version=VERSION,
            model=self.model,
            calls=u.calls,
            prompt_tokens=u.prompt_tokens,
            cached_tokens=u.cached_tokens,
            completion_tokens=u.completion_tokens,
            cost_usd=u.cost_usd,
        )
        return {"knowledge": knowledge, "llm_calls": [call]}

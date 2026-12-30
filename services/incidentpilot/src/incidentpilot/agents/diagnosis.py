"""Diagnosis: root cause with cited facts, hypotheses and ruled-out alternatives. No tools.

A diagnosis that cites an evidence id or a knowledge citation that does not exist is sent back once
(hallucinated evidence), then escalated.
"""

from typing import Any

from langchain_core.language_models import BaseChatModel

from incidentpilot.agents.common import alert_block, evidence_block, gave_up
from incidentpilot.agents.prompting import fence, system_prompt
from incidentpilot.agents.structured import ask
from incidentpilot.workflow.state import Diagnosis, IncidentState

STALE_MINUTES = 10.0
VERSION = "v2"


def unknown_ids(diagnosis: Diagnosis, state: IncidentState) -> list[str]:
    evidence = {e.id for e in state.evidence}
    cited = {i for f in diagnosis.confirmed_facts for i in f.evidence_ids}
    cited |= {i for r in diagnosis.ruled_out for i in r.evidence_ids}
    problems = [f"evidence id {i} does not exist" for i in sorted(cited - evidence)]
    known = set()
    if state.knowledge is not None:
        known = {h.citation for h in state.knowledge.history + state.knowledge.runbook}
    problems += [f"citation {c} does not exist" for c in diagnosis.citations if c not in known]
    return problems


def knowledge_block(state: IncidentState) -> str:
    if state.knowledge is None:
        return "## Knowledge\nnone"
    hits = state.knowledge.history + state.knowledge.runbook
    rows = [f"[{h.citation}] ({h.source_type}) {h.snippet}" for h in hits]
    return "## Knowledge\n" + fence("knowledge base", "\n\n".join(rows) or "none")


class DiagnosisAgent:
    def __init__(self, model: BaseChatModel, max_loops: int) -> None:
        self.model, self.max_loops = model, max_loops
        self.system = system_prompt("diagnosis", VERSION, Diagnosis)

    def __call__(self, state: IncidentState) -> dict[str, Any]:
        rounds_left = max(0, self.max_loops - (state.investigation_rounds - 1))
        parts = [alert_block(state), evidence_block(state.evidence), knowledge_block(state)]
        if state.stopped_minutes >= STALE_MINUTES:
            # only after a long pause in a live incident; replays never pause
            parts.append(
                f"Note: this incident was stopped for {state.stopped_minutes:.0f} minutes after "
                "some of this evidence was collected, so it may no longer describe the system. "
                "Ask for fresh checks if your conclusion depends on it."
            )
        parts.append(f"Investigation rounds left: {rounds_left}.")
        user = "\n\n".join(parts)

        def check(diagnosis: Diagnosis) -> list[str]:
            return unknown_ids(diagnosis, state)

        answer = ask(self.model, "diagnosis", VERSION, self.system, user, Diagnosis, check)
        if answer.value is None:
            return {
                "llm_calls": answer.calls,
                "escalation_reason": gave_up("diagnosis", answer.problems),
            }
        return {"llm_calls": answer.calls, "diagnosis": answer.value}

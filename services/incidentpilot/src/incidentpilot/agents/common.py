"""Pieces of the changing prompt part that several agents share."""

from incidentpilot.agents.prompting import compact, fence
from incidentpilot.workflow.state import Evidence, IncidentState


def alert_block(state: IncidentState) -> str:
    return "## Alert\n" + fence("alert", compact(state.alert.model_dump()))


def evidence_block(evidence: list[Evidence], heading: str = "Evidence") -> str:
    """Evidence ids with one-line summaries only, never the raw results (decision 43)."""
    rows = [f"{e.id} [{e.tool}{'' if e.ok else ', failed'}] {e.summary}" for e in evidence]
    return f"## {heading}\n" + fence("evidence notes", "\n".join(rows) or "none")


def gave_up(agent: str, problems: list[str]) -> str:
    return f"{agent} output was invalid twice: " + "; ".join(problems[:3])

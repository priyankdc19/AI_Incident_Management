"""The incident report, written in code from the state: no model, so it cannot add claims."""

from typing import Any

from incidentpilot.workflow.state import IncidentState


def report(state: IncidentState) -> dict[str, Any]:
    lines = [
        f"# Incident {state.incident_id}",
        "",
        f"- Alert: {state.alert.name} on {state.alert.service} ({state.alert.signal}), "
        f"started {state.alert.starts_at}",
        f"- Source: {state.source}" + (f" (bundle {state.bundle_id})" if state.bundle_id else ""),
        f"- Outcome: {state.outcome}"
        + (f" ({state.escalation_reason})" if state.escalation_reason else ""),
    ]
    if state.triage:
        lines.append(f"- Severity: {state.triage.severity}, signal {state.triage.signal}")
    if state.diagnosis:
        d = state.diagnosis
        cause = f"{d.root_cause} (`{d.root_cause_code}`, confidence {d.confidence:.2f})"
        lines += ["", "## Diagnosis", "", cause, ""]
        lines += [f"- Fact: {f.statement} [{', '.join(f.evidence_ids)}]" for f in d.confirmed_facts]
        lines += [f"- Hypothesis: {h}" for h in d.hypotheses]
        lines += [
            f"- Ruled out: {r.cause}: {r.reason} [{', '.join(r.evidence_ids)}]" for r in d.ruled_out
        ]
        if d.citations:
            lines.append(f"- Knowledge cited: {', '.join(d.citations)}")
    if state.proposal:
        p = state.proposal
        lines += [
            "",
            "## Proposal",
            "",
            f"`{p.action}` {p.params or ''} (risk {p.risk}): {p.expected_effect}",
        ]
        if p.rationale:
            lines.append(f"Rationale: {p.rationale}")
        lines.append(f"Approval: {state.approval_status or 'not needed'}")
    if state.verification:
        lines += ["", "## Verification", "", state.verification.summary]
    lines += ["", "## Evidence", ""]
    lines += [f"- {e.id} `{e.tool}` {e.summary}" for e in state.evidence]
    cost = sum(c.cost_usd for c in state.llm_calls)
    calls = sum(c.calls for c in state.llm_calls)
    models = sorted({c.model for c in state.llm_calls})
    lines += ["", f"Model calls: {calls}, cost ${cost:.4f}, models: {', '.join(models)}"]
    return {"report": "\n".join(lines)}

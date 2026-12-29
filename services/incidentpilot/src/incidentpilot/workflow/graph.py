"""The incident workflow as a LangGraph graph.

triage -> investigate -> retrieve_knowledge -> diagnose -> propose_remediation -> approval ->
execute -> verify -> report. Each investigation turn is its own step, so a run saved in a checkpoint
goes on from its last finished turn. The routing is code, not the model: diagnose loops back to
investigate when it asks for more evidence (bounded), and low confidence, an agent failure or an
`escalate_to_human` proposal go to `escalate`, which hands the incident to a person. Approval stops
the run until a person decides: approve goes on to execute, reject hands the incident over, and a
revision request goes back to the proposal with the person's comment (bounded by the step limit).
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from incident_catalog import ActionKind
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.errors import GraphInterrupt
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from incidentpilot import tracing
from incidentpilot.harness.limits import Limits
from incidentpilot.harness.pause import PausedError, model_stop
from incidentpilot.harness.policy import ToolUnavailableError
from incidentpilot.workflow.settings import WorkflowSettings
from incidentpilot.workflow.state import (
    IncidentState,
    Outcome,
    RemediationProposal,
    TimelineEvent,
    Verification,
)

RECURSION_LIMIT = 500


class Node(Protocol):
    """A workflow step: reads the state, returns only the fields it sets."""

    def __call__(self, state: IncidentState) -> dict[str, Any]: ...


@dataclass(frozen=True)
class Agents:
    """The workflow's agent nodes. Each reads the state and returns only the fields it sets."""

    triage: Node
    investigate: Node
    retrieve_knowledge: Node
    diagnose: Node
    propose_remediation: Node
    approval: Node
    execute: Node
    verify: Node
    report: Node


def _traced(name: str, node: Node) -> Node:
    """Run a node in its own trace span. Waiting for a person and a pause end the span as what
    they are, not as errors; any other exception is recorded as one."""

    def run(state: IncidentState) -> dict[str, Any]:
        stopped: GraphInterrupt | PausedError | None = None
        with tracing.span(name, "agent") as span:
            try:
                update = node(state)
            except GraphInterrupt as waiting:
                stopped = waiting
                span.update(output="waiting for a person")
            except PausedError as pause:
                stopped = pause
                span.update(output=f"paused ({pause.kind})", status_message=pause.reason)
                span.update(level="WARNING")
            else:
                notes = [e.note for e in update.get("timeline", []) if e.note]
                span.update(output={"changed": sorted(update), "notes": notes})
        if stopped is not None:
            raise stopped
        return update

    return run


def _timed(name: str, node: Node) -> Node:
    """Run a node and time it: on its own timeline note if it wrote one, else on a new entry."""

    def run(state: IncidentState) -> dict[str, Any]:
        start = time.perf_counter()
        update = node(state)
        seconds = round(time.perf_counter() - start, 3)
        events: list[TimelineEvent] = list(update.get("timeline", []))
        own = [e for e in events if e.node == name and e.kind == "step"]
        if own:
            own[-1].seconds = seconds
        else:
            events.append(TimelineEvent(node=name, seconds=seconds))
        return {**update, "timeline": events}

    return run


PauseCheck = Callable[[IncidentState], str | None]


def _guarded(name: str, node: Node, limits: Limits, requested: PauseCheck | None = None) -> Node:
    """The harness around an agent step: no step past the step limit or budget, a tool server that
    stays unreachable after its retries stops the step, and so does a model that is down,
    rate-limited or out of its daily budget. A live incident pauses (`PausedError`, decision 51)
    with nothing of the step saved, so it resumes by running the step again; a replay hands the
    incident to a person with the reason. Nothing continues silently. A pause a person asked for
    (`requested`) is taken here too, before the step."""

    def run(state: IncidentState) -> dict[str, Any]:
        if state.escalation_reason:
            # a person handed the paused incident over: the route goes on to `escalate`
            return {}
        live = state.source == "live"
        asked = requested(state) if live and requested else None
        if asked:
            raise PausedError("manual", asked)
        reason = limits.breach(state)
        if reason is not None and live:
            raise PausedError("step_limit" if limits.step_breach(state) else "budget", reason)
        if reason is None:
            try:
                return node(state)
            except ToolUnavailableError as error:
                if live:
                    raise PausedError("tool_server", str(error)) from error
                reason = str(error)
            except Exception as error:
                pause = model_stop(error) if live else None
                if pause is None:
                    raise
                raise pause from error
        note = TimelineEvent(node=name, note=f"stopped: {reason}")
        update: dict[str, Any] = {"escalation_reason": reason, "timeline": [note]}
        if state.round_evidence:
            # a round cut short keeps what it found, for the report
            update |= {"evidence": state.round_evidence, "round_evidence": [], "round_turns": []}
        return update

    return run


def _investigate(node: Node) -> Node:
    """An investigation turn. The round's time adds up over its turns; the round gets one
    timeline entry and counts as one step, when it ends."""

    def run(state: IncidentState) -> dict[str, Any]:
        start = time.perf_counter()
        update = node(state)
        seconds = state.round_seconds + time.perf_counter() - start
        if update.get("round_turns"):
            return {**update, "round_seconds": seconds}
        events: list[TimelineEvent] = list(update.get("timeline", []))
        own = [e for e in events if e.node == "investigate" and e.kind == "step"]
        if own:
            own[-1].seconds = round(seconds, 3)
        else:
            events.append(TimelineEvent(node="investigate", seconds=round(seconds, 3)))
        rounds = state.investigation_rounds + 1
        return {**update, "timeline": events, "round_seconds": 0.0, "investigation_rounds": rounds}

    return run


def after_investigate(state: IncidentState) -> str:
    if state.escalation_reason:
        return "escalate"
    return "investigate" if state.round_turns else "retrieve_knowledge"


def escalate(state: IncidentState) -> dict[str, Any]:
    """Hand the incident to a person. A diagnosed incident with no proposal yet (low confidence, or
    the remediation agent gave up) gets an explicit `escalate_to_human` proposal, so every diagnosed
    incident ends with a catalog decision a person can review."""
    reason = state.escalation_reason
    if reason is None and state.approval_status == "expired":
        reason = f"approval {state.approval_id} expired before a decision"
    if reason is None and state.approval_status == "rejected":
        reason = f"{state.approval_by} rejected the proposal"
        if state.approval_comment:
            reason += f": {state.approval_comment}"
    if reason is None and state.proposal is not None:
        reason = "the proposal is to hand the incident to a person"
    if reason is None and state.diagnosis is not None:
        reason = f"diagnosis confidence {state.diagnosis.confidence:.2f} is below the threshold"
    update: dict[str, Any] = {"outcome": "escalated", "escalation_reason": reason}
    if state.diagnosis is not None and state.proposal is None:
        update["proposal"] = RemediationProposal(
            action="escalate_to_human",
            risk="low",
            expected_effect="a person reviews the evidence and the leading hypothesis",
            rationale=reason or "",
        )
    return update


def outcome_after_verify(proposal: RemediationProposal, verification: Verification) -> Outcome:
    if not verification.recovered:
        return "escalated"
    return "closed_no_action" if proposal.kind is ActionKind.MONITOR else "resolved"


def _verify(node: Node) -> Node:
    def run(state: IncidentState) -> dict[str, Any]:
        update = node(state)
        if state.proposal is None:
            raise ValueError("verify runs only after a proposal")
        verification: Verification = update["verification"]
        outcome = outcome_after_verify(state.proposal, verification)
        reason = None
        if outcome == "escalated":
            reason = (
                "the symptom did not recover"
                if verification.observed
                else "recovery cannot be observed in a replay recording"
            )
        return {**update, "outcome": outcome, "escalation_reason": reason}

    return run


def _next_or_escalate(next_node: str) -> Callable[[IncidentState], str]:
    """Any agent that gave up (for example after a failed parse) sets `escalation_reason`."""

    def route(state: IncidentState) -> str:
        return "escalate" if state.escalation_reason else next_node

    route.__name__ = f"to_{next_node}"
    return route


def after_diagnosis(settings: WorkflowSettings) -> Callable[[IncidentState], str]:
    def route(state: IncidentState) -> str:
        diagnosis = state.diagnosis
        if state.escalation_reason or diagnosis is None:
            return "escalate"
        loops_used = state.investigation_rounds - 1
        if not diagnosis.enough_evidence and loops_used < settings.max_investigation_loops:
            return "investigate"
        if diagnosis.confidence < settings.escalation_confidence:
            return "escalate"
        return "propose_remediation"

    return route


def after_proposal(state: IncidentState) -> str:
    if state.escalation_reason or state.proposal is None:
        return "escalate"
    kind = state.proposal.kind
    if kind is ActionKind.ESCALATE:
        return "escalate"
    return "verify" if kind is ActionKind.MONITOR else "approval"


def after_approval(state: IncidentState) -> str:
    if state.escalation_reason:
        return "escalate"
    return {"approved": "execute", "revision_requested": "propose_remediation"}.get(
        state.approval_status or "", "escalate"
    )


def build_graph(
    agents: Agents,
    settings: WorkflowSettings,
    checkpointer: BaseCheckpointSaver[Any] | None = None,
    remember: Node | None = None,
    pause_requested: PauseCheck | None = None,
) -> CompiledStateGraph[IncidentState, None, IncidentState, IncidentState]:
    limits = Limits.from_settings(settings)

    def step(name: str, node: Node) -> Node:
        return _timed(name, _traced(name, _guarded(name, node, limits, pause_requested)))

    graph = StateGraph(IncidentState)
    graph.add_node("triage", step("triage", agents.triage))
    investigate = _investigate(agents.investigate)
    guarded = _guarded("investigate", investigate, limits, pause_requested)
    graph.add_node("investigate", _traced("investigate", guarded))
    graph.add_node("retrieve_knowledge", step("retrieve_knowledge", agents.retrieve_knowledge))
    graph.add_node("diagnose", step("diagnose", agents.diagnose))
    graph.add_node("propose_remediation", step("propose_remediation", agents.propose_remediation))
    graph.add_node("approval", step("approval", agents.approval))
    graph.add_node("execute", step("execute", agents.execute))
    graph.add_node("verify", _timed("verify", _traced("verify", _verify(agents.verify))))
    graph.add_node("escalate", _timed("escalate", _traced("escalate", escalate)))
    graph.add_node("report", _timed("report", _traced("report", agents.report)))

    graph.add_edge(START, "triage")
    graph.add_conditional_edges(
        "triage", _next_or_escalate("investigate"), ["investigate", "escalate"]
    )
    graph.add_conditional_edges(
        "investigate", after_investigate, ["investigate", "retrieve_knowledge", "escalate"]
    )
    graph.add_conditional_edges(
        "retrieve_knowledge", _next_or_escalate("diagnose"), ["diagnose", "escalate"]
    )
    graph.add_conditional_edges(
        "diagnose",
        after_diagnosis(settings),
        ["investigate", "propose_remediation", "escalate"],
    )
    graph.add_conditional_edges(
        "propose_remediation", after_proposal, ["approval", "verify", "escalate"]
    )
    graph.add_conditional_edges(
        "approval", after_approval, ["execute", "propose_remediation", "escalate"]
    )
    graph.add_conditional_edges("execute", _next_or_escalate("verify"), ["verify", "escalate"])
    graph.add_edge("verify", "report")
    graph.add_edge("escalate", "report")
    if remember is None:
        graph.add_edge("report", END)
    else:
        graph.add_node("remember", _timed("remember", _traced("remember", remember)))
        graph.add_edge("report", "remember")
        graph.add_edge("remember", END)
    # Every investigation turn is a graph step, so one run takes more than LangGraph's default of
    # 25; the harness's own step limit and turn limits are what bound a run.
    return graph.compile(checkpointer=checkpointer).with_config(recursion_limit=RECURSION_LIMIT)

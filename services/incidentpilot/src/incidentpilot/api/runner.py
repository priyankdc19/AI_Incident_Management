"""Runs one live incident through the workflow. Everything with a connection (model, tools,
knowledge store) is built per incident and closed afterwards.
"""

import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import CheckpointTuple
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command
from psycopg import Connection
from psycopg.rows import DictRow
from psycopg_pool import ConnectionPool

from incidentpilot import tracing
from incidentpilot.agents.build import build_agents
from incidentpilot.agents.diagnosis import STALE_MINUTES
from incidentpilot.agents.tools import McpTools
from incidentpilot.api import incidents
from incidentpilot.harness.approvals import PostgresApprovals, utc_now
from incidentpilot.harness.audit import AuditEntry, AuditLog, PostgresAuditLog
from incidentpilot.harness.pause import PausedError
from incidentpilot.knowledge.retrieve import Retriever
from incidentpilot.knowledge.settings import KnowledgeSettings
from incidentpilot.knowledge.store import QdrantStore
from incidentpilot.llm import LLMClient, LLMSettings, chat_model
from incidentpilot.memory import LongTermMemory
from incidentpilot.workflow.graph import PauseCheck, build_graph
from incidentpilot.workflow.settings import WorkflowSettings
from incidentpilot.workflow.state import Alert, IncidentState, TimelineEvent

logger = logging.getLogger(__name__)

Pool = ConnectionPool[Connection[DictRow]]
Graph = CompiledStateGraph[IncidentState, None, IncidentState, IncidentState]
# builds the graph for one run and returns it with what closes its connections
BuildGraph = Callable[
    [WorkflowSettings, Pool, PostgresSaver, AuditLog, PauseCheck], tuple[Graph, Callable[[], None]]
]


def _nothing() -> None:
    pass


def config(incident_id: str) -> RunnableConfig:
    return {"configurable": {"thread_id": incident_id}}


def continuing(
    incident_id: str,
    saved: CheckpointTuple | None,
    alert: Alert | None,
    change: dict[str, Any],
    now: datetime,
) -> tuple[IncidentState | None, dict[str, Any]]:
    """How to continue an incident with no new input: from its stored alert if it never reached
    a checkpoint, else from the checkpoint with `change` applied first (a person's allowance or
    hand-over) and, after a long stop, the time stopped and a timeline note (decision 51)."""
    if saved is None:
        if alert is None:
            raise ValueError(f"incident {incident_id} has no checkpoint and no stored alert")
        return IncidentState(incident_id=incident_id, source="live", alert=alert), {}
    minutes = (now - datetime.fromisoformat(saved.checkpoint["ts"])).total_seconds() / 60
    change = dict(change)
    if minutes >= STALE_MINUTES:
        state = IncidentState.model_validate(saved.checkpoint["channel_values"])
        change["stopped_minutes"] = state.stopped_minutes + minutes
        note = (
            f"continued after {minutes:.0f} minutes stopped; evidence from before may be out of "
            "date, and verification re-checks the live system"
        )
        change["timeline"] = [TimelineEvent(node="resume", note=note, kind="note")]
    return None, change


def live_graph(
    settings: WorkflowSettings,
    connections: Pool,
    checkpointer: PostgresSaver,
    audit: AuditLog,
    requested: PauseCheck,
) -> tuple[Graph, Callable[[], None]]:
    """The real graph: the OpenRouter model, the live MCP servers, Qdrant and Postgres."""
    llm_settings, knowledge = LLMSettings(), KnowledgeSettings()
    llm = LLMClient(llm_settings)
    store = QdrantStore(knowledge.qdrant_url, knowledge.qdrant_collection)

    def close() -> None:
        llm.close()
        store.close()

    try:
        tools = McpTools.live(settings.mcp_base_url)
        retriever = Retriever(store, llm)
        approvals = PostgresApprovals(connections)
        agents = build_agents(
            chat_model(llm_settings), tools, retriever, settings, audit, approvals
        )
        memory = LongTermMemory(
            connections,
            store,
            lambda text: llm.embed(text).vector,
            settings.long_term_memory_writes,
        )
        graph = build_graph(
            agents, settings, checkpointer, remember=memory, pause_requested=requested
        )
    except Exception:
        close()
        raise
    return graph, close


def run_live(
    incident_id: str,
    graph_input: IncidentState | Command[Any] | None,
    settings: WorkflowSettings,
    connections: ConnectionPool[Connection[DictRow]],
    checkpointer: PostgresSaver,
    change: dict[str, Any] | None = None,
    build: BuildGraph = live_graph,
) -> None:
    """Start an incident (`graph_input` is its first state), resume one waiting for approval
    (`Command(resume=<decision>)`) or continue a paused or interrupted one (`None`, with an
    optional `change` to the state first), until it ends, waits for approval or pauses.

    Each run is a root span in the incident's one Langfuse trace, whose id goes on the incident."""
    with tracing.incident(incident_id, "live") as trace:
        if trace is not None:
            with connections.connection() as conn:
                incidents.set_trace(conn, incident_id, trace)
        _drive(incident_id, graph_input, settings, connections, checkpointer, change, build)
    tracing.flush()


def _drive(
    incident_id: str,
    graph_input: IncidentState | Command[Any] | None,
    settings: WorkflowSettings,
    connections: Pool,
    checkpointer: PostgresSaver,
    change: dict[str, Any] | None,
    build: BuildGraph,
) -> None:
    with connections.connection() as conn:
        incidents.set_status(conn, incident_id, "running")
    audit = PostgresAuditLog(connections, incident_id, "live", settings.audit_schema)

    def requested(state: IncidentState) -> str | None:
        with connections.connection() as conn:
            return incidents.requested_pause(conn, state.incident_id)

    close = _nothing
    try:
        graph, close = build(settings, connections, checkpointer, audit, requested)
        if graph_input is None:
            with connections.connection() as conn:
                alert = incidents.alert_of(conn, incident_id)
            saved = checkpointer.get_tuple(config(incident_id))
            graph_input, update = continuing(incident_id, saved, alert, change or {}, utc_now())
            if update:
                graph.update_state(config(incident_id), update)
            result = {"stopped_minutes": round(update.get("stopped_minutes", 0.0), 1)}
            audit.record(AuditEntry("harness", "resume", "resumed", result=result))
        values: dict[str, Any] = graph.invoke(graph_input, config(incident_id))
        waiting = bool(graph.get_state(config(incident_id)).interrupts)
        final = IncidentState.model_validate(values)
    except PausedError as stop:
        # nothing of the stopped step was saved: continuing runs it again
        with connections.connection() as conn:
            at = incidents.pause(conn, incident_id, stop.kind, stop.reason, utc_now())
        result = {"kind": stop.kind, "reason": stop.reason, "resume_at": at and at.isoformat()}
        audit.record(AuditEntry(actor="harness", action="pause", outcome="paused", result=result))
        logger.warning("incident %s paused (%s): %s", incident_id, stop.kind, stop.reason)
        return
    except Exception as error:
        logger.exception("incident %s failed", incident_id)
        with connections.connection() as conn:
            incidents.set_status(conn, incident_id, "failed", error=type(error).__name__)
        return
    finally:
        close()
    if waiting:
        # saved in the checkpoint; POST /approvals/{id} resumes it
        with connections.connection() as conn:
            incidents.set_status(conn, incident_id, "awaiting_approval")
        logger.info("incident %s waits for approval", incident_id)
        return
    with connections.connection() as conn:
        incidents.set_status(conn, incident_id, "done", outcome=final.outcome)
    logger.info("incident %s done: %s", incident_id, final.outcome)

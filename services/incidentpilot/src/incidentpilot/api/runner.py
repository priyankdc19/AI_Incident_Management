"""Runs one live incident through the workflow. Everything with a connection (model, tools,
knowledge store) is built per incident and closed afterwards.
"""

import logging
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg import Connection
from psycopg.rows import DictRow
from psycopg_pool import ConnectionPool

from incidentpilot.agents.build import build_agents
from incidentpilot.agents.tools import McpTools
from incidentpilot.api import incidents
from incidentpilot.harness.approvals import PostgresApprovals
from incidentpilot.harness.audit import PostgresAuditLog
from incidentpilot.knowledge.retrieve import Retriever
from incidentpilot.knowledge.settings import KnowledgeSettings
from incidentpilot.knowledge.store import QdrantStore
from incidentpilot.llm import LLMClient, LLMSettings, chat_model
from incidentpilot.memory import LongTermMemory
from incidentpilot.workflow.graph import build_graph
from incidentpilot.workflow.settings import WorkflowSettings
from incidentpilot.workflow.state import IncidentState

logger = logging.getLogger(__name__)


def config(incident_id: str) -> RunnableConfig:
    return {"configurable": {"thread_id": incident_id}}


def run_live(
    state: IncidentState,
    settings: WorkflowSettings,
    connections: ConnectionPool[Connection[DictRow]],
    checkpointer: PostgresSaver,
) -> None:
    with connections.connection() as conn:
        incidents.set_status(conn, state.incident_id, "running")
    llm_settings, knowledge = LLMSettings(), KnowledgeSettings()
    llm = LLMClient(llm_settings)
    store = QdrantStore(knowledge.qdrant_url, knowledge.qdrant_collection)
    try:
        tools = McpTools.live(settings.mcp_base_url)
        audit = PostgresAuditLog(connections, state.incident_id, "live", settings.audit_schema)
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
        graph = build_graph(agents, settings, checkpointer, remember=memory)
        values: dict[str, Any] = graph.invoke(state, config(state.incident_id))
        waiting = bool(graph.get_state(config(state.incident_id)).interrupts)
        final = IncidentState.model_validate(values)
    except Exception as error:
        logger.exception("incident %s failed", state.incident_id)
        with connections.connection() as conn:
            incidents.set_status(conn, state.incident_id, "failed", error=type(error).__name__)
        return
    finally:
        llm.close()
        store.close()
    if waiting:
        # saved in the checkpoint; the approval endpoints (6.2c) resume it
        with connections.connection() as conn:
            incidents.set_status(conn, state.incident_id, "awaiting_approval")
        logger.info("incident %s waits for approval", state.incident_id)
        return
    with connections.connection() as conn:
        incidents.set_status(conn, state.incident_id, "done", outcome=final.outcome)
    logger.info("incident %s done: %s", state.incident_id, final.outcome)

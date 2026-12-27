"""Runs one live incident through the workflow. Everything with a connection (model, tools,
knowledge store) is built per incident and closed afterwards.
"""

import logging
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import Command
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
    incident_id: str,
    graph_input: IncidentState | Command[Any],
    settings: WorkflowSettings,
    connections: ConnectionPool[Connection[DictRow]],
    checkpointer: PostgresSaver,
) -> None:
    """Start an incident (`graph_input` is its first state) or resume one waiting for approval
    (`graph_input` is `Command(resume=<decision>)`), until it ends or waits again."""
    with connections.connection() as conn:
        incidents.set_status(conn, incident_id, "running")
    llm_settings, knowledge = LLMSettings(), KnowledgeSettings()
    llm = LLMClient(llm_settings)
    store = QdrantStore(knowledge.qdrant_url, knowledge.qdrant_collection)
    try:
        tools = McpTools.live(settings.mcp_base_url)
        audit = PostgresAuditLog(connections, incident_id, "live", settings.audit_schema)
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
        values: dict[str, Any] = graph.invoke(graph_input, config(incident_id))
        waiting = bool(graph.get_state(config(incident_id)).interrupts)
        final = IncidentState.model_validate(values)
    except Exception as error:
        logger.exception("incident %s failed", incident_id)
        with connections.connection() as conn:
            incidents.set_status(conn, incident_id, "failed", error=type(error).__name__)
        return
    finally:
        llm.close()
        store.close()
    if waiting:
        # saved in the checkpoint; POST /approvals/{id} resumes it
        with connections.connection() as conn:
            incidents.set_status(conn, incident_id, "awaiting_approval")
        logger.info("incident %s waits for approval", incident_id)
        return
    with connections.connection() as conn:
        incidents.set_status(conn, incident_id, "done", outcome=final.outcome)
    logger.info("incident %s done: %s", incident_id, final.outcome)

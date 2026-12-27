"""Run the workflow on one recorded bundle in replay mode and log its report.

    uv run python -m incidentpilot.workflow.run <bundle_id> [--incident-id ID] [--resume]
        [--auto-approve]

`--resume` continues the saved run with that incident id from its last checkpoint.
`--auto-approve` approves the proposal without a person (evaluation only; audited as such);
without it a change proposal stops the run at the approval step.

Reads the bundle only through the MCP servers (named and logged as `replay`), never its label.
"""

import argparse
import json
import logging
import uuid

from langchain_core.runnables import RunnableConfig

from incidentpilot.agents.build import build_agents
from incidentpilot.agents.tools import McpTools
from incidentpilot.harness import approvals
from incidentpilot.harness.audit import PostgresAuditLog
from incidentpilot.knowledge.retrieve import Retriever
from incidentpilot.knowledge.settings import ROOT, KnowledgeSettings
from incidentpilot.knowledge.store import QdrantStore
from incidentpilot.llm import LLMClient, LLMSettings, chat_model
from incidentpilot.workflow.checkpoint import pool, postgres_checkpointer
from incidentpilot.workflow.graph import build_graph
from incidentpilot.workflow.settings import WorkflowSettings
from incidentpilot.workflow.state import Alert, IncidentState

logger = logging.getLogger(__name__)
BUNDLES = ROOT / "datasets" / "output" / "bundles"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("bundle_id")
    parser.add_argument("--incident-id", default=f"replay-{uuid.uuid4().hex[:8]}")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--auto-approve", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    bundle = BUNDLES / args.bundle_id
    settings, llm_settings, knowledge = WorkflowSettings(), LLMSettings(), KnowledgeSettings()
    settings = settings.model_copy(update={"eval_auto_approve": args.auto_approve})
    model = chat_model(llm_settings)
    tools = McpTools.replay(bundle)
    llm = LLMClient(llm_settings)
    store = QdrantStore(knowledge.qdrant_url, knowledge.qdrant_collection)
    alert = Alert.from_webhook(json.loads((bundle / "alert.json").read_text(encoding="utf-8")))
    start = IncidentState(
        incident_id=args.incident_id,
        source="replay",
        bundle_id=args.bundle_id,
        alert=alert,
    )
    connections = pool(settings, size=2)
    try:
        audit = PostgresAuditLog(connections, start.incident_id, "replay", settings.audit_schema)
        with connections.connection() as conn:
            approvals.setup(conn)
        stored = approvals.PostgresApprovals(connections)
        agents = build_agents(model, tools, Retriever(store, llm), settings, audit, stored)
        with postgres_checkpointer(settings) as saver:
            graph = build_graph(agents, settings, saver)
            config: RunnableConfig = {"configurable": {"thread_id": start.incident_id}}
            final = IncidentState.model_validate(
                graph.invoke(None if args.resume else start, config)
            )
            waiting = bool(graph.get_state(config).interrupts)
    finally:
        llm.close()
        store.close()
        connections.close()
    if waiting:
        logger.info("%s waits for approval at %s", start.incident_id, final.proposal)
        return
    logger.info("%s", final.report)


if __name__ == "__main__":
    main()

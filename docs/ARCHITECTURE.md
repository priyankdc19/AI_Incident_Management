# Architecture — IncidentPilot AI

## Two systems
- **System A — Demo financial app (the "production" being watched):** FastAPI API + background worker +
  PostgreSQL, exporting Prometheus metrics and shipping logs to Loki. A **fault controller** breaks it on purpose
  (reversible faults) and stores the true cause where agents cannot read it.
- **System B — IncidentPilot AI:** receives Alertmanager alerts, runs a LangGraph workflow of agents that call
  MCP tools and Agentic RAG, pauses for human approval, executes approved remediation through the harness,
  verifies recovery, and writes the incident report and long-term memory.

## Incident flow
1. Fault controller injects a fault into System A.
2. Prometheus detects it; Alertmanager sends a webhook to IncidentPilot.
3. **Triage agent** classifies severity and category.
4. **Investigation agent** queries metrics, logs and recent changes through MCP.
5. **Knowledge** step (Agentic RAG) retrieves similar past incidents and runbooks from Qdrant.
6. **Diagnosis agent** produces a root-cause hypothesis with cited evidence.
7. **Remediation agent** proposes an action from an approved action catalog.
8. **Human approval** (LangGraph interrupt) — approve / reject / request revision.
9. Harness executes the approved action against System A only.
10. **Verification agent** checks recovery with independent measurements; resolves or escalates.
11. Report written; verified resolution stored as long-term memory; Langfuse holds the trace.

## Planned repository layout (folders are created by the phase that needs them)
```
services/demo_app/          Phase 1  FastAPI app + worker (System A)
services/fault_controller/  Phase 2  fault injection API + hidden ground truth
services/incidentpilot/     Phase 4-7 agents, harness, RAG, API, evals (System B)
services/mcp_servers/       Phase 4  metrics, logs, remediation MCP servers
datasets/                   Phase 3  generator, schemas, splits, manifests
frontend/                   Phase 8  React dashboard
infra/                      Phase 0+ docker-compose, prometheus, alertmanager, loki config
docs/                       specs, decisions, phase prompts
```

## Ports (local)
IncidentPilot API 8000 · demo app 8001 · fault controller 8002 · frontend 5173 · Postgres 5432 ·
Qdrant 6333 · Prometheus 9090 · Alertmanager 9093 · Loki 3100 · Grafana 3000 · Ollama 11434

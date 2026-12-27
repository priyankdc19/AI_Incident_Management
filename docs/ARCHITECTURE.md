# Architecture — IncidentPilot AI

## Two systems
- **System A — Demo financial app (the "production" being watched):** FastAPI API + background worker +
  PostgreSQL + admin API, calling an **FX provider stub**, exporting Prometheus metrics and JSON logs.
  A **fault controller** breaks it on purpose (12 reversible faults with overlapping symptoms), adds background
  noise, and stores the true cause where agents cannot read it.
- **System B — IncidentPilot AI:** receives Alertmanager alerts, runs a LangGraph workflow of agents that call
  MCP tools and Agentic RAG, pauses for human approval, executes approved remediation through the harness,
  verifies recovery, and writes the incident report and long-term memory.

## Incident flow
1. Fault controller injects a fault into System A while routine noise (changes, harmless warnings) runs.
2. Prometheus detects the symptom; Alertmanager sends a symptom-based alert (never a cause) to IncidentPilot.
3. **Triage agent** classifies severity and category.
4. **Investigation agent** queries metrics, logs, config, DB activity and recent changes through MCP.
5. **Knowledge** step (Agentic RAG) retrieves similar past incidents and runbooks from Qdrant.
6. **Diagnosis agent** produces a root-cause hypothesis with cited evidence and the causes it ruled out.
7. **Remediation agent** proposes an action from the catalog, or escalation, or no action.
8. **Human approval** (LangGraph interrupt) — approve / reject / request revision.
9. Harness executes the approved action through the remediation MCP server, which calls the demo admin API
   (or the fault controller's narrow restart endpoint). Only the fault controller mounts the Docker socket.
10. **Verification agent** checks recovery with independent measurements; resolves or escalates.
11. Report written; verified resolution stored as long-term memory; Langfuse holds the trace.

## Offline evaluation flow
A campaign runner records real fault runs as replay bundles (labels stored separately). The evaluation runner
starts the same MCP servers in replay mode on a bundle, runs the workflow, then scores it against the hidden label.

## Improvement loop (optional, Phase 9)
After an evaluation batch, the improvement agent reads dev and live runs, reports failure patterns, tests up to three
proposals on the validation comparison, and opens a PR with those that pass. The owner reviews and merges.

## Planned repository layout (folders are created by the phase that needs them)
```
services/demo_app/          Phase 1  FastAPI app + worker + admin API + FX stub (System A)
services/fault_controller/  Phase 2  fault injection, noise, restart endpoint, hidden ground truth
services/incidentpilot/     Phase 4-9 agents, harness, RAG, API, evals, improvement agent (System B)
services/mcp_servers/       Phase 4  metrics, logs, platform, remediation MCP servers (live and replay)
services/catalog/           Phase 3  shared action catalog and recorded query set (incident_catalog)
datasets/                   Phase 3  campaign runner, bundles, splits, baselines, manifests
frontend/                   Phase 8  React dashboard
infra/                      Phase 0+ docker-compose, prometheus, alertmanager, loki config
docs/                       specs, decisions, phase prompts
```

## Ports (local)
IncidentPilot API 8000 · demo app 8001 · fault controller 8002 · FX stub 8003 · worker metrics 8004 · MCP servers 8010 (one process, four paths, decision 41) · third-party Prometheus MCP 8011 (decision 42) ·
frontend 5173 · Postgres 5432 · Qdrant 6333 · Prometheus 9090 · Alertmanager 9093 · Loki 3100 · Ollama 11434

## Postgres databases and schemas
- `demo_app`: System A's data. IncidentPilot's role reads only `change_events` and session activity.
- `incidentpilot`, schema `ground_truth`: fault runs and labels; the fault controller writes, the evaluation runner reads, IncidentPilot's role is denied.
- `incidentpilot`, schema `workflow`: owned by IncidentPilot's role (`incidentpilot_app`); LangGraph checkpoints (decision 47), the `incidents` index, the `resolutions` table (long-term memory, decision 49) the `approvals` table (decision 58) and the `executions` ledger, written only by the remediation MCP server, one row per approval ever run (decision 59).
- `incidentpilot`, schema `audit`: the append-only audit log `audit.events` (decision 55); owned by the admin and created by the database setup step; IncidentPilot's role may only INSERT and SELECT, the evaluation runner only SELECT, and a trigger refuses UPDATE, DELETE and TRUNCATE for everyone.

## IncidentPilot API (Phase 5.3)
`uv run python -m incidentpilot.api` (or `.\tasks.ps1 api`) runs on the host at 127.0.0.1:8000, where Alertmanager's
webhook already points (`host.docker.internal:8000`). `POST /alerts`, `GET /incidents`, `GET /incidents/{id}`. Incidents
run one at a time in a background thread, in live mode against the MCP servers on port 8010. Approvals (Phase 6):
`GET /approvals/pending` lists what waits for a person, `POST /approvals/{id}` (`approve`, `reject`,
`request_revision`, `by`, `comment`) resumes the waiting incident; there is no login in the demo. Pauses (decision 62):
`POST /incidents/{id}/pause`, `/resume` and `/continue` (`allow_more` or `hand_over`); on start the API pauses
incidents the last stop left unfinished, and a thread continues every due pause every 30 s.

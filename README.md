# IncidentPilot AI

An agentic incident management system. A demo financial application is broken on purpose; a team of
LangGraph agents investigates through MCP tools and RAG, proposes a fix, waits for human approval,
applies it in a sandbox, verifies recovery, and records everything for evaluation.

> Status: in development. See [STATUS.md](STATUS.md).

## How it works
1. A fault controller injects one of 12 reversible failures into the demo app, alongside routine background noise.
   Several failures share the same symptom, so the cause cannot be guessed from the alert.
2. Prometheus detects the symptom and Alertmanager sends a webhook to IncidentPilot.
3. Agents triage, investigate (metrics, logs, config, DB activity, recent changes via MCP), retrieve similar past
   incidents (Qdrant), and diagnose with cited evidence and the causes they ruled out.
4. A remediation is proposed from an approved action catalog, or the incident is escalated or closed without action. **A person must approve any action.**
5. The approved action runs through a harness (allowlists, budgets, audit log), then recovery is verified independently.
6. Every run is traced in Langfuse. Accuracy is measured on recorded real fault runs and compared with simple
   baselines, so the results show whether the agent investigates or only recognises alerts.

All failures are injected into a local sandbox. Nothing touches real infrastructure.

## Quick start
Needs Docker Desktop, uv, Ollama, and an OpenRouter key. On macOS or Linux, run `tasks.ps1` with PowerShell 7 (`pwsh`).
```powershell
copy .env.example .env      # then fill in OPENROUTER_API_KEY and replace every change-me value
uv sync
.\tasks.ps1 up              # builds and starts the stack; first start seeds about 2 million transactions
uv run --env-file .env python scripts/check_health.py
.\tasks.ps1 check           # lint, types, tests
```

Once up: demo API http://127.0.0.1:8001/docs · Prometheus http://127.0.0.1:9090 · Alertmanager http://127.0.0.1:9093 ·
Loki http://127.0.0.1:3100. Traffic: `uv run python scripts/load.py` (modes `steady`, `variable`, `spike`; see `--help`).
To run the demo app outside Docker instead: `uv run python -m demo_app setup | serve | worker | fx-stub`.
Fault controller (local only, `X-API-Key`): http://127.0.0.1:8002/docs, for example
`POST /faults/worker_paused/inject`, `GET /faults/active`, `POST /faults/{run_id}/revert`,
`POST /noise/start` and `POST /noise/stop` (background change events and warnings).

## Docs
- [Diagrams (flowcharts for every phase)](docs/diagrams/README.md) · [Spec](docs/SPEC.md) · [Architecture](docs/ARCHITECTURE.md) · [Tech stack](docs/TECH_STACK.md) · [Decisions](docs/DECISIONS.md)
- [Coding standards](docs/CODING_STANDARDS.md) · [Phase plans](docs/prompts/) · [Agent instructions](AGENTS.md)

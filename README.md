# IncidentPilot AI

An agentic incident management system. A demo financial application is broken on purpose; a team of
LangGraph agents investigates through MCP tools and RAG, proposes a fix, waits for human approval,
applies it in a sandbox, verifies recovery, and records everything for evaluation.

> Status: in development. See [STATUS.md](STATUS.md).

## How it works
1. A fault controller injects a reversible failure into the demo app (API down, DB pool exhaustion, batch job failure).
2. Prometheus detects it and Alertmanager sends a webhook to IncidentPilot.
3. Agents triage, investigate (metrics, logs, recent changes via MCP), retrieve similar past incidents (Qdrant), and diagnose with cited evidence.
4. A remediation is proposed from an approved action catalog. **A person must approve it.**
5. The approved action runs through a harness (allowlists, budgets, audit log), then recovery is verified independently.
6. Every run is traced in Langfuse and scored against held-out datasets.

All failures are injected into a local sandbox. Nothing touches real infrastructure.

## Quick start (Windows)
Needs Docker Desktop, uv, Ollama, and an OpenRouter key.
```powershell
copy .env.example .env      # then fill in OPENROUTER_API_KEY and POSTGRES_PASSWORD
uv sync
.\tasks.ps1 up              # Postgres and Qdrant
uv run --env-file .env python scripts/check_health.py
.\tasks.ps1 check           # lint, types, tests
```

## Docs
- [Spec](docs/SPEC.md) · [Architecture](docs/ARCHITECTURE.md) · [Tech stack](docs/TECH_STACK.md) · [Decisions](docs/DECISIONS.md)
- [Coding standards](docs/CODING_STANDARDS.md) · [Phase plans](docs/prompts/) · [Agent instructions](AGENTS.md)

# Tech stack — IncidentPilot AI

One page listing every technology, why it is here, and where it is pinned.
**IMPORTANT:** do not add a framework that is not on this page without first adding an entry to
`docs/DECISIONS.md` and updating this file. Exact Python versions live in `uv.lock`; exact npm versions
will live in `package-lock.json` (Phase 8). Decision numbers refer to `docs/DECISIONS.md`.

## Language and tooling
- **Python 3.12** (pinned in `.python-version`, decision 8): widest wheel support for LangGraph, MCP and Qdrant.
- **uv workspace** (decision 7): one lockfile, one package per service. Never use `pip install`.
- **ruff** (lint + format, line length 100), **mypy strict**, **pytest** (decision 9). One gate: `.\tasks.ps1 check`.
- **Pydantic v2 and pydantic-settings**: every boundary (API, MCP tool, agent output, dataset record) is a typed model; config comes from env.
- **PowerShell `tasks.ps1`**: Windows task runner (`check`, `up`, `down`).

## Agents and orchestration
- **LangGraph** (decision 13): runs the incident workflow as a graph with typed state, conditional edges,
  Postgres checkpoints (short-term memory) and `interrupt` for human approval.
- **LangChain adapters only** (decision 13): `langchain-core` tool and message types, a ChatOpenAI-compatible
  model pointed at OpenRouter, and Ollama chat/embedding classes. **IMPORTANT:** agents are plain LangGraph
  nodes; we do not use LangChain's high-level agent executors because they hide the loop that the harness
  must limit and audit.
- **Official MCP Python SDK (FastMCP)**: we build four servers (metrics, logs, platform, remediation) with live and
  replay data sources, and consume one third-party server (decision 15). The MCP client in IncidentPilot is the only way agents reach tools.
- **Harness (our own code, Phase 6)**: allowlists, budgets, timeouts, retries, audit log wrapped around every tool call.

## LLMs and embeddings (decisions 1, 11)
- **OpenRouter `openai/gpt-6-luna`**: agent reasoning and tool calling. Key in `.env` only.
- **Ollama, local**: `qwen3-embedding:0.6b` for embeddings (1024 dimensions); `qwen3:4b` as offline fallback.
- **Why hybrid:** a 16 GB laptop with an integrated GPU cannot run a strong tool-calling model beside the container stack.
- `services/incidentpilot/src/incidentpilot/llm.py` runs on the LangChain adapters (decision 46): `chat_model()` for agents, `LLMClient` for the knowledge base.
- **Generator and judge models via OpenRouter** (decision 17): a different model family from the agent (for example
  DeepSeek or Qwen) writes runbooks, history reports and noise text; id pinned in Phase 3 after a cost pilot. No new install.

## Data stores
- **PostgreSQL 16**: one container, several databases. `demo_app` (System A), `incidentpilot` (incidents,
  approvals, audit log, checkpoints, memory) and a restricted `ground_truth` schema (Phase 2). 512 MB limit.
- **Qdrant v1.12.4**: vectors for runbooks, historical reports and verified resolutions, with metadata filters. 1 GB limit.
- **SQLAlchemy 2 + Alembic**: ORM and migrations for the demo app and IncidentPilot.

## Demo system (System A)
- **FastAPI + uvicorn**: the Financial Data API and every IncidentPilot HTTP endpoint.
- **Background worker**: Python process reading settlement and reconciliation jobs from Postgres.
- **FX provider stub**: tiny FastAPI service standing in for an external rate provider.
- **Faker (fixed seed)** and SQL `generate_series`: deterministic seed data.
- **Docker Engine API**: used only by the fault controller (decision 18).

## Observability and alerting
- **Prometheus**: metrics scraping and alert rules. **Alertmanager**: webhook to IncidentPilot `POST /alerts`.
- **Loki + Grafana Alloy**: JSON log files on a shared volume, shipped by Alloy (decision 25).
- **prometheus-client**: `/metrics` on the API (8001) and worker (8004).
- **Langfuse Cloud, free tier** (decision 3): one trace per incident, evaluation scores, cost tracking.
  Self-hosting is rejected because it needs ClickHouse, Redis and MinIO.

## Frontend (Phase 8)
- **React + TypeScript (strict) + Vite + Tailwind**, **TanStack Query** for API state.
- Calls FastAPI directly (decision 2); no Node gateway. **ESLint + Prettier**.
- **Playwright MCP `@playwright/mcp@0.0.87`** (decision 10): the coding agent verifies every UI in a real browser.

## Infrastructure and CI
- **Docker Compose** (project name `incidentpilot`) with memory limits on every container; WSL2 capped at 8 GB (decision 12).
- **GitHub Actions** (from Phase 1, decision 21): lint, type check, unit tests; Phase 7 adds a small offline eval subset. **GitHub CLI** for repo work.
- **PowerShell 7 (`pwsh`)** runs `tasks.ps1` on macOS and Linux; Windows PowerShell 5.1 is enough on Windows.
- Total local stack budget: about 8 GB RAM, of which the demo stack should stay near 5 GB.

## Deliberately not used
- **Node API gateway**: extra moving part for a solo build (decision 2).
- **Self-hosted Langfuse, Redis, Kafka, Kubernetes**: too heavy for 16 GB and not needed to demonstrate the ideas.
- **LLM-generated evidence or labels**: evidence is recorded from real runs, labels come from the fault controller (decisions 6, 16).
- **Grafana** (decision 19), **Locust** (the load script is a small aiohttp script, decision 32), **Docker socket proxy** (decision 18).
- **LangChain agent executors and LangServe**: see the IMPORTANT note under Agents.
- **Fully local reasoning model**: slower and weaker at tool calling on this hardware (decision 1).

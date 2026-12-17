# IncidentPilot AI

An agentic incident management system that detects, investigates, and safely remediates real
failures in a demo financial application, with human approval, full observability, and measurable evaluation.

> Status: in development. See [STATUS.md](STATUS.md) for progress.

## What it shows
- Multi-agent investigation with LangGraph
- MCP tool servers (built and third-party) for metrics, logs, and remediation
- Agentic RAG over past incidents and runbooks (Qdrant)
- Short- and long-term memory
- Harness engineering: tool allowlists, budgets, timeouts, audit log
- Human-in-the-loop approval before any change
- Evaluation on held-out datasets plus live fault-injection runs, traced in Langfuse

## Docs
- [Architecture](docs/ARCHITECTURE.md) · [Decisions](docs/DECISIONS.md) · [Build prompts by phase](docs/prompts/)

All failures are injected into a local sandbox application. Nothing touches real infrastructure.

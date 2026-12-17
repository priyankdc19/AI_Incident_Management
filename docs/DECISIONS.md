# Decision log

Each entry: date · decision · why · alternatives considered.

1. **2026-12-17 · Hybrid LLM.** OpenRouter `openai/gpt-6-luna` for agent reasoning; Ollama locally for embeddings and offline fallback.
   Why: 16 GB RAM with an integrated GPU cannot reliably run a tool-calling 7–8B model beside the container stack.
   Alternative: fully local Ollama (slower, weaker tool calling).
2. **2026-12-17 · No Node API gateway.** React calls FastAPI directly. Why: fewer moving parts for a solo build. Alternative: Node + Express gateway.
3. **2026-12-17 · Langfuse Cloud free tier.** Why: self-hosted Langfuse needs ClickHouse, Redis and MinIO (too heavy for 16 GB).
4. **2026-12-17 · MCP scope.** Build 3 servers (metrics, logs, remediation) and consume 1 third-party server (chosen in Phase 4).
5. **2026-12-17 · Start with 3 live fault types:** API down, latency / DB connection pool exhaustion, batch job failure. More only after the end-to-end demo works.
6. **2026-12-17 · Deterministic dataset labels.** Ground truth comes from scenario specs and the fault controller, never from an LLM.
7. **2026-12-17 · uv workspace.** One lockfile, one package per service.
8. **2026-12-17 · Python 3.12 pinned.** Why: widest library support (LangGraph, MCP SDK, Qdrant client); 3.15 is too new for some wheels.
9. **2026-12-17 · Code quality gate = ruff (lint + format) + mypy strict + pytest**, run via `.\tasks.ps1 check`.
10. **2026-12-17 · Playwright MCP (`@playwright/mcp@0.0.87`, pinned, `--isolated`)** for the coding agent to test UIs in a real browser.
    Note: it verifies behaviour in the browser (dashboard, Grafana, API docs pages); code quality itself is enforced by decision 9.
11. **2026-12-17 · Local models are Qwen.** Embeddings: `qwen3-embedding:0.6b`. Offline fallback LLM: `qwen3:4b`.
    Why: Qwen 3 supports tool calling in Ollama (Gemma 3 does not natively), and a 4B model fits beside Docker on 16 GB.
    Alternatives: `embeddinggemma`, `nomic-embed-text`; `gemma3:4b` (no native tool calling). No Ollama account needed for local models.
12. **2026-12-17 · WSL2 capped at 8 GB RAM / 6 CPUs / 4 GB swap** via `C:\Users\<user>\.wslconfig`, leaving room for Windows and Ollama.
13. **2026-12-17 · LangGraph orchestrates; LangChain only as thin adapters.** Agents are plain LangGraph nodes; `langchain-core` types plus ChatOpenAI (OpenRouter) and Ollama classes are used for model access and Langfuse callbacks.
    Why: LangGraph gives typed state, Postgres checkpoints and `interrupt` for approval; LangChain agent executors hide the loop that the harness must limit and audit.
    Alternatives: full LangChain agents (less control), custom loop (reinvents checkpoints). Current `llm.py` (httpx) stays until Phase 5, then moves behind the adapters.

# STATUS — IncidentPilot AI

**Current phase:** Phase 0 — Foundation
**Next task:** Phase 1 — Demo financial app (`docs/prompts/PHASE_01_DEMO_APP.md`). Awaiting owner go-ahead.
**Blockers:** none.

Detailed per-task checklists and success criteria live at the bottom of each `docs/prompts/PHASE_*.md` file.

## Environment check (2026-12-17)
- [x] Git 2.56.1
- [x] Python 3.12.12 via uv (project pinned; system Python 3.15 not used)
- [x] uv 0.13.12 — workspace synced, `uv.lock` created
- [x] Node 26.14 / npm 11.21
- [x] WSL2 — installed; `.wslconfig` caps it at 8 GB / 6 CPUs
- [x] Docker Desktop 29.10.2 — installed (engine not started yet)
- [x] Ollama 0.40.23 — installed and running; Qwen models downloading
- [x] GitHub CLI 2.108.0 — installed
- [x] OpenRouter key in `.env`

## Phase checklist
- [x] **Phase 0 — Foundation** (1–2 days) · `PHASE_00_FOUNDATION.md` — 10 of 10 tasks done — success criteria met
- [ ] **Phase 1 — Demo financial app** (3 days) · `PHASE_01_DEMO_APP.md`
- [ ] **Phase 2 — Fault injection controller** (2 days) · `PHASE_02_FAULT_INJECTION.md`
- [ ] **Phase 3 — Dataset generator + validator** (3 days) · `PHASE_03_DATASETS.md`
- [ ] **Phase 4 — MCP servers + Agentic RAG** (3 days) · `PHASE_04_MCP_RAG.md`
- [ ] **Phase 5 — LangGraph agents + memory** (4 days) · `PHASE_05_AGENTS_MEMORY.md`
- [ ] **Phase 6 — Harness + human-in-the-loop** (3 days) · `PHASE_06_HARNESS_HITL.md`
- [ ] **Phase 7 — Evaluation + Langfuse** (3 days) · `PHASE_07_EVALUATION.md`
- [ ] **Phase 8 — React dashboard + demo** (3 days) · `PHASE_08_DASHBOARD_DEMO.md`

## Log
- 2026-12-17 — Phase 0 started. Created repo, AGENTS.md/CLAUDE.md, MASTER_PROMPT, ARCHITECTURE, DECISIONS, all phase prompt files, .gitignore, .env.example. Verified local toolchain.
- 2026-12-17 — Created `.env` from template (git-ignored). uv workspace on Python 3.12 with 4 service packages; ruff + mypy strict + pytest pass via `.\tasks.ps1 check`.
- 2026-12-17 — Added CODING_STANDARDS.md, context map in AGENTS.md, Playwright MCP (`.mcp.json`), success criteria + checklist in every phase file.
- 2026-12-17 — Owner installed WSL2, Docker Desktop, Ollama, gh. Created `.wslconfig` (8 GB cap). Switched local models to Qwen (`qwen3-embedding:0.6b`, fallback `qwen3:4b`); decision 11.
- 2026-12-17 — 0.4 done: `infra/docker-compose.yml` (Postgres 16 + Qdrant, health checks, mem limits), init script, `scripts/check_health.py` passes. 0.5 code: `llm.py` + mocked tests + `scripts/smoke_llm.py`; Ollama embedding verified (1024 dims), chat awaits OpenRouter key. Pushed repo to GitHub (public).
- 2026-12-17 — 0.5 done: `smoke_llm.py` gets a reply from openai/gpt-6-luna and a 1024-dim Ollama embedding. Only 0.6 (Playwright MCP) remains.
- 2026-12-17 — 0.6 done: Playwright MCP connected in `/mcp`. Phase 0 complete.
- 2026-12-17 — Docs batch for review: added TECH_STACK.md and SPEC.md, decision 13 (LangGraph + thin LangChain adapters), rewrote README and AGENTS.md, expanded all phase plans (1-8) with deliverables, design notes, tests, risks and checklists. Awaiting owner review before Phase 1.

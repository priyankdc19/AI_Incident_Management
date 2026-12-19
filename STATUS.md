# STATUS — IncidentPilot AI

**Current phase:** Phase 3 — Fault campaign + datasets
**Next task:** Phase 3 — Fault campaign + datasets, task 3.2 (`docs/prompts/PHASE_03_DATASETS.md`).
**Blockers:** none.

Detailed per-task checklists and success criteria live at the bottom of each `docs/prompts/PHASE_*.md` file.

Estimates for Phases 2–9 were revised on 2026-12-18 (see log); the phase files keep the original estimates.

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
- [x] **Phase 0 — Foundation** (estimated 1–2 days, took about 1 day) · `PHASE_00_FOUNDATION.md` — 10 of 10 tasks done — success criteria met
- [x] **Phase 1 — Demo financial app** (estimated 4–5 days, took about 6 hours) · `PHASE_01_DEMO_APP.md` — tasks 1.1–1.4 done — success criteria met
- [x] **Phase 2 — Fault injection controller** (estimated 1 day, took about 1.5 days) · `PHASE_02_FAULT_INJECTION.md` — tasks 2.1–2.3 done — success criteria met
- [ ] **Phase 3 — Fault campaign + datasets** (1 day + about 20 h of machine time over 2–3 nights) · `PHASE_03_DATASETS.md` — task 3.1 done
- [ ] **Phase 4 — MCP servers + Agentic RAG** (1 day) · `PHASE_04_MCP_RAG.md`
- [ ] **Phase 5 — LangGraph agents + memory** (1–2 days; prompt tuning) · `PHASE_05_AGENTS_MEMORY.md`
- [ ] **Phase 6 — Harness + human-in-the-loop** (1 day) · `PHASE_06_HARNESS_HITL.md`
- [ ] **Phase 7 — Evaluation + Langfuse** (1–2 days + evaluation run time) · `PHASE_07_EVALUATION.md`
- [ ] **Phase 8 — React dashboard + demo** (1 day) · `PHASE_08_DASHBOARD_DEMO.md`
- [ ] **Phase 9 — Improvement agent (optional)** (1 day) · `PHASE_09_IMPROVEMENT_AGENT.md`

## Log
- 2026-12-17 — Phase 0 started. Created repo, AGENTS.md/CLAUDE.md, MASTER_PROMPT, ARCHITECTURE, DECISIONS, all phase prompt files, .gitignore, .env.example. Verified local toolchain.
- 2026-12-17 — Created `.env` from template (git-ignored). uv workspace on Python 3.12 with 4 service packages; ruff + mypy strict + pytest pass via `.\tasks.ps1 check`.
- 2026-12-17 — Added CODING_STANDARDS.md, context map in AGENTS.md, Playwright MCP (`.mcp.json`), success criteria + checklist in every phase file.
- 2026-12-17 — Owner installed WSL2, Docker Desktop, Ollama, gh. Created `.wslconfig` (8 GB cap). Switched local models to Qwen (`qwen3-embedding:0.6b`, fallback `qwen3:4b`); decision 11.
- 2026-12-17 — 0.4 done: `infra/docker-compose.yml` (Postgres 16 + Qdrant, health checks, mem limits), init script, `scripts/check_health.py` passes. 0.5 code: `llm.py` + mocked tests + `scripts/smoke_llm.py`; Ollama embedding verified (1024 dims), chat awaits OpenRouter key. Pushed repo to GitHub (public).
- 2026-12-17 — 0.5 done: `smoke_llm.py` gets a reply from openai/gpt-6-luna and a 1024-dim Ollama embedding. Only 0.6 (Playwright MCP) remains.
- 2026-12-17 — 0.6 done: Playwright MCP connected in `/mcp`. Phase 0 complete.
- 2026-12-17 — Docs batch for review: added TECH_STACK.md and SPEC.md, decision 13 (LangGraph + thin LangChain adapters), rewrote README and AGENTS.md, expanded all phase plans (1-8) with deliverables, design notes, tests, risks and checklists. Awaiting owner review before Phase 1.
- 2026-12-18 — Robustness changes after the project review: symptom-based alerts, 12-fault catalog with confusable groups and no-action cases, inject–fix–recover label checks, noise and decoy changes, 4 MCP servers with live/replay sources, datasets from recorded real runs, baselines/ablations/intervals, no Docker socket in remediation, Grafana dropped, CI from Phase 1. Decisions 14–21; SPEC, ARCHITECTURE, TECH_STACK, AGENTS, README and phase plans 1–8 updated.
- 2026-12-18 — Added optional Phase 9 (improvement agent): failure-pattern reports, gated prompt/runbook proposals as PRs, protected paths, owner merges. Decision 22; SPEC section 9, AGENTS, ARCHITECTURE updated.
- 2026-12-18 — 1.1 done: demo app API (companies, financials, transactions, transfers, jobs), admin API with the catalog actions, runtime config in Postgres with a control pool (decision 23), 8 flags with the connection-reuse path, Alembic migration, deterministic seed (2M transactions in about 5 s), 53 DB-backed tests (decision 24). Index effect measured: capacity about 300 → 75 req/s; p95 162 → 703 ms at 40 clients. Load script must be open-loop (1.4).
- 2026-12-18 — 1.2 done: worker (8 runtime-adjustable slots, config validation and known-good marking, settlement ratios, watermark reconciliation, 60 s reconciliation scheduler), FX stub on :8003 with keyed delay/error control, `GET /api/fx/quote` with cached-rates and rounding-v2 flags, migration 0002 (job results). Seed fix: every company now has accounts in all five currencies. 85 tests pass; API + worker + stub smoke-tested together.
- 2026-12-18 — 1.3 done: Prometheus metrics with the agreed names (API :8001, worker :8004, separate registries), JSON logs with trace ids, Dockerfile for the demo app, Compose services (setup, API, worker, FX stub, Prometheus, Loki, Alloy) with memory limits (about 0.7 GB idle), GitHub Actions CI with a Postgres service. Alloy instead of Promtail (decision 25).
- 2026-12-18 — 1.4 done: 6 symptom-based Prometheus alerts, Alertmanager webhook from `ALERT_WEBHOOK_URL`, open-loop `scripts/load.py` (steady / variable / spike, seeded). Verified: `ApiUnavailable` fires about 11 s after the API stops and resolves on restart; 30 min of variable load fires nothing (p95 58 ms, 0 errors); stack about 1 GB. **Issue found in the index test:** at 100 requests/s, dropping the transactions index locked the API up (requests queued 240 s for worker threads, Postgres at 520% CPU starved the Docker VM), so `ApiUnavailable` fired instead of latency/error alerts and recreating the index did not recover it without a restart. That would have given Phase 2 a fault whose symptom was an outage and whose own fix did not work. **Changes:** the API now sheds load past 32 requests in progress (503 at once; health, metrics and admin never shed) and Postgres is limited to 2 CPUs (decision 27). Re-run: transactions p95 16 ms → about 1.4 s, about 45% of requests shed, `ApiHighErrorRate` fires within 80 s, the API stays reachable, and recreating the index recovers it within 30 s.
- 2026-12-18 — CI green on GitHub for the 1.4 push (run 50296468659). Phase 1 complete.
- 2026-12-18 — Estimates revised: Phases 0–1 took about 1 day and 6 hours against 1–2 and 4–5 days, because the original estimates assumed a solo developer writing and learning everything. Coding phases cut to about 1 day each; machine time (Phase 3 fault runs, about 20 h) and result-driven tuning (Phases 5 and 7) are kept with a margin. Total about 8–10 working days plus 2–3 nights of runs, down from about 30 days.
- 2026-12-19 — 2.1 done: fault controller service (inject / revert / active with its own key, seeded variants, idempotent revert, 15 min auto-revert, startup cleanup), `/ops/restart` with its own key and allowlist, runs in the `ground_truth` schema (IncidentPilot role denied, checked live), 8 faults (decision 28). Live check at 100 requests/s variable load: all 8 fire their expected alert in 45–121 s and clear within 100 s of revert. **Issues found:** `db_pool_too_small` never fired (requests hold a connection 3–5 ms, so even one connection serves the peak) and was replaced by `api_concurrency_limit_too_low` (the in-flight limit is now a runtime setting with an admin action); `bad_feature_flag` gave about 4% errors, under the 5% alert, and now fails any quote from or to CHF/JPY (decision 29). `scripts/load.py` stalled once at its 1,000-request client cap while the API stayed healthy; to look at in 2.3.
- 2026-12-19 — 2.2 done: seeded noise generator (`/noise/start|stop`: routine change events, harmless flag toggles, harmless bad requests), own neutral change event in 60% of config-fault runs, decoys in 30% of runs, run `context` column; faults `lock_contention`, `fx_provider_errors`, `bad_input_batch`, `transient_spike`; leak-word test (static text, alerting config, demo app code, runtime text under every fault and the noise) (decision 30). Live check with noise on: 6 min of noise alone fires nothing; lock 76 s, FX errors 91 s, bad input 20 s (ReconciliationMismatch), spike fires and clears on its own. **Issues found:** spike at +250/s did nothing (raised to +400–500/s for 120–180 s); a noise "warning" transfer was a real $5 transfer (fixed, and now tested against the real API); lock contention shows as errors on all endpoints, not "reads fine" (SPEC updated).
- 2026-12-19 — 2.3 done: live inject-fix-recover check for all 12 faults (`.\tasks.ps1 fault-check`, marked `live`, out of CI; decision 31) and `docs/FAULTS.md`. Result: 12 of 12 pass in 81 min: each expected alert fires in 40-105 s, the controller's expected proposal recovers it in 10-100 s (295 s for bad input, the alert's 5-minute window), every tempting wrong fix leaves the symptom, the spike clears on its own with or without an action, and no action repairs bad ledger rows. `bad_feature_flag` passed on its retry: Windows Modern Standby paused the whole machine for 11 minutes mid-run (screen-off timeout); keep the screen on during live checks. Phase 2 complete.
- 2026-12-19 — Load-generator fix before Phase 3 (decision 32): `scripts/load.py` stalled because its httpx client used a whole CPU core at 150-300 req/s while the load peaks at 140/s; switched to aiohttp (1,200-1,900 req/s at about 25-30% of a core). After a pause (laptop standby) it now skips missed arrivals and logs them instead of bursting up to 1,000 requests. Verified: 12 min of variable load through `missing_index` at a traffic peak with no stall (in-flight stayed near 32, the API's own limit), and a 30 s process freeze logged "skipped 3044 arrivals" with no burst.
- 2026-12-19 — 3.1 done: `docs/DATASETS.md` (bundle schema as of `observed_at` = webhook + 60 s with a named PromQL query set, label schema with root-cause codes, seeded plan with seed groups: 77 history / 55 dev / 44 validation / 58 test, `lock_contention` only in test, discard rules, leakage test, LLM rules, publishing) and the shared action catalog package `services/catalog` (`incident_catalog`: 10 actions, bounds, routes, proposal matching), now used by the fault controller and the live check (decisions 33, 34). The catalog exposed that the lock answer's pid exists only after apply; expected-answer columns are now filled after apply. Verified on the rebuilt stack.
- 2026-12-19 — Planning: prompt-injection handling added to Phases 4-7 (typed untrusted fields, fenced prompts, harness flag, planted-instruction check with follow rate) and SPEC section 7 (decision 35). Docs only.


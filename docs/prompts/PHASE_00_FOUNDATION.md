# Phase 0 — Foundation (1–2 days)

**Goal:** a working local toolchain and an empty but runnable project skeleton.
**ADLC concepts:** requirements, solution architecture, environment management, reproducibility.

## 0.1 Repository and agent docs — DONE (2026-12-17)

## 0.2 Install the runtime (done by the owner, needs admin + reboot)
Run in an **Administrator PowerShell**:
```powershell
wsl --install                      # enables WSL2 + Ubuntu; reboot when asked
winget install -e --id Docker.DockerDesktop
winget install -e --id Ollama.Ollama
winget install -e --id GitHub.cli  # optional, for pushing to GitHub
```
After reboot: open Docker Desktop once, accept terms, confirm "Use WSL 2 based engine" is on.
Create `C:\Users\<you>\.wslconfig` to stop Docker from using all RAM:
```ini
[wsl2]
memory=8GB
processors=6
swap=4GB
```
Then run `wsl --shutdown` and restart Docker Desktop. Check: `docker run --rm hello-world` and `ollama --version`.

## 0.3 Prompt — Python workspace skeleton — DONE (2026-12-17)
> Read AGENTS.md, docs/MASTER_PROMPT.md and STATUS.md. Create a uv workspace at the repo root with members
> `services/demo_app`, `services/fault_controller`, `services/incidentpilot`, `services/mcp_servers`.
> Each member gets a minimal `pyproject.toml`, a `src/<package>/__init__.py`, and one passing pytest.
> Add ruff and pytest as dev dependencies at the root, plus a `Makefile`-equivalent `tasks.ps1` with
> `lint`, `test`, `up`, `down` commands (the owner is on Windows). Run `uv sync`, `uv run ruff check .`,
> `uv run pytest`. Update STATUS.md.

## 0.4 Prompt — Base infrastructure
> Create `infra/docker-compose.yml` with PostgreSQL 16 and Qdrant only, each with a named volume,
> a health check and a memory limit (Postgres 512 MB, Qdrant 1 GB). Postgres creates databases
> `demo_app` and `incidentpilot` via an init script. Read credentials from `.env`. Add
> `scripts/check_health.py` that verifies both services respond. Explain `docker compose up -d`,
> volumes and health checks to the owner in a few sentences. Update STATUS.md.

## 0.5 Prompt — LLM smoke test
> Add `services/incidentpilot/src/incidentpilot/llm.py` with a small provider-agnostic client:
> `chat()` uses OpenRouter (OpenAI-compatible API, model from `LLM_MODEL`), `embed()` uses Ollama
> (`EMBEDDING_MODEL`). Add `scripts/smoke_llm.py` that sends one chat message and embeds one sentence,
> printing latency and vector length. Unit tests mock HTTP; the smoke script is the only real call.
> Never log the API key. Update STATUS.md.

## Success criteria (all must be true to close the phase)
- `.\tasks.ps1 check` passes (ruff lint + format, mypy strict, pytest).
- Playwright MCP shows as connected in Claude Code (`/mcp`).
- `docker compose -f infra/docker-compose.yml up -d` brings Postgres and Qdrant to healthy.
- `uv run python scripts/smoke_llm.py` gets a reply from GPT-6 Luna and an embedding from Ollama.
- STATUS.md updated; first commit pushed to a private or public GitHub repo (owner's choice).

## Checklist
- [x] 0.1 Repo, git, AGENTS.md/CLAUDE.md, MASTER_PROMPT, ARCHITECTURE, DECISIONS, phase prompts, STATUS.md
- [x] 0.1b `.env` created from `.env.example` (owner pastes OpenRouter key)
- [x] 0.1c CODING_STANDARDS.md, context map in AGENTS.md, Playwright MCP in `.mcp.json`
- [x] 0.3 uv workspace (Python 3.12), 4 service packages, ruff + mypy + pytest, `tasks.ps1`
- [x] 0.2 WSL2 + Docker Desktop + Ollama + GitHub CLI installed; `.wslconfig` memory cap created
- [x] 0.2a Docker Desktop started; engine responds and compose stack runs; `hello-world` verified
- [x] 0.2b `ollama pull qwen3-embedding:0.6b` and `ollama pull qwen3:4b`
- [x] 0.4 docker-compose with Postgres + Qdrant healthy; `scripts/check_health.py` passes
- [x] 0.5 `scripts/smoke_llm.py` gets a GPT-6 Luna reply and an Ollama embedding (verified 2026-12-17: reply in 2.0 s, 1024-dim embedding)
- [x] 0.6 Playwright MCP connects in Claude Code (`/mcp` shows it)
- [x] 0.7 First commit pushed to GitHub

## Retrospective (closed 2026-12-17)
- Done: uv workspace, quality gate, Postgres + Qdrant compose stack with health checks, LLM smoke test, Playwright MCP, GitHub repo.
- Learned: Docker progress output on stderr breaks PowerShell with `$ErrorActionPreference = "Stop"`; `tasks.ps1 up/down` now relax it.
- Learned: write docs as UTF-8 (a cp1252 write once broke `STATUS.md` and `ruff format`).
- Carry forward: `llm.py` uses raw httpx and moves behind LangChain adapters in Phase 5 (decision 13).


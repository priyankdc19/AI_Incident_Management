# Coding standards — IncidentPilot AI

Read before writing or reviewing code. `.\tasks.ps1 check` must pass before any task is reported done.

## Environment
- Python 3.12 (pinned in `.python-version`), managed only by **uv**. Never use `pip install`.
- Add a dependency to the right package: `uv add --package incidentpilot langgraph`. Dev tools: `uv add --dev <tool>`.
- `uv.lock` is committed. Run code with `uv run ...`.
- Frontend: npm with a committed `package-lock.json`.

## Python style
- Ruff is the formatter and linter (line length 100). No manual style debates: ruff decides.
- Type hints on every function, including return types. mypy runs in strict mode.
- Pydantic v2 models for anything crossing a boundary (API, MCP tool, agent output, dataset record). No raw dicts across modules.
- Small modules with one responsibility. Business logic never inside FastAPI route functions or MCP tool functions — those are thin adapters.
- Names: `snake_case` functions and modules, `PascalCase` classes, `UPPER_CASE` constants. Descriptive, no abbreviations except well-known ones (`db`, `id`, `llm`).
- Docstrings for public functions and classes: one line on *what* and *why*, not a restatement of the code.
- No `print` in services; use the structured logger (JSON: `service`, `level`, `message`, `incident_id`/`trace_id`).
- Configuration comes from environment variables via a Pydantic `Settings` class per service. No literals for URLs, ports, keys.
- Keep it simple, do not overcomplicate.
- Comments only when necessary.
- Be concise: a short README and no emojis.
- IMPORTANT: avoid overly defensive code. Handle exceptions only when necessary.

## Errors and safety
- Never swallow exceptions silently. Catch specific exceptions, log with context, re-raise or return a typed error.
- Every external call (LLM, MCP, HTTP, DB) has a timeout.
- Secrets only from `.env`; never logged, never in exceptions, never in test fixtures.
- Remediation code paths check approval before acting and write an audit record — no exceptions.
- Runtime agent code must not import from `datasets/**/labels*` or the fault controller's ground-truth module.

## Tests
- pytest; test files named `test_<module>.py` and unique across the repo.
- Each feature: happy path + at least one failure path. Safety features also need negative tests (prove the bad thing cannot happen).
- Unit tests never call real LLMs or the network; mock at the client boundary. Real calls live in `scripts/` smoke tests or marked integration tests (`@pytest.mark.integration`).
- Tests are deterministic: fixed seeds, no reliance on wall-clock timing where avoidable.
- Database tests run against a throwaway database on the local Postgres (for example `demo_app_test`), created
  and dropped by the test session. Start the stack first (`.\tasks.ps1 up`).

## Agents and prompts
- Agent prompts live as versioned files in `services/incidentpilot/prompts/<agent>/v<N>.md`; never inline long prompts in code.
- Every agent returns a Pydantic model; parse failures are handled (retry once, then escalate).
- Changing a prompt version requires a validation-split eval comparison before adopting it.

## TypeScript / React (Phase 8)
- TypeScript `strict: true`; no `any` without a comment explaining why.
- ESLint + Prettier; components small and typed; API types generated or mirrored from FastAPI's OpenAPI schema.
- UI changes are verified in a real browser via the Playwright MCP before reporting done.

## Git
- Small commits, imperative messages (`Add fault controller revert endpoint`). One task, one commit.
- Never commit `.env`, data dumps, or generated datasets outside `datasets/` manifests.

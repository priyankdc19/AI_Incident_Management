# AGENTS.md — entry point for the coding agent

You are building **IncidentPilot AI**, an agentic incident management system that investigates
real, deliberately injected failures in a small demo financial application.

## Always read at session start (and nothing else yet)
1. `AGENTS.md` (this file)
2. `docs/MASTER_PROMPT.md` — role, stack, rules
3. `STATUS.md` — current phase, next task, blockers

## Context map — open a file only when its trigger applies
| Read this | When |
|---|---|
| `docs/prompts/PHASE_<NN>_*.md` | The active phase named in STATUS.md (only that one) |
| `docs/CODING_STANDARDS.md` | Before writing or reviewing any code |
| `docs/ARCHITECTURE.md` | Adding a service, port, folder or cross-service call |
| `docs/DECISIONS.md` | Choosing a library/approach, or before changing an earlier decision (then add a new entry) |
| `docs/DATASETS.md` (Phase 3+) | Touching dataset schemas, labels, splits or evaluation data |
| `docs/FAULTS.md` (Phase 2+) | Touching fault injection or remediation actions |
| `docs/runbooks/*.md` (Phase 4+) | Writing RAG content or remediation logic |
| Source code | Find it with filename/symbol search first; open only the files the task touches |
| Official framework docs (web) | Only when an API detail must be verified |

Never load the whole repository. Never re-read a doc you already read this session unless it changed.

## Non-negotiable rules
- Never commit secrets. Secrets live in `.env` (git-ignored); document new keys in `.env.example`.
- Remediation runs only against the local demo app, only after a valid human approval.
- Runtime agents must never read ground-truth labels (`datasets/**/labels.jsonl`, fault controller state).
- One bounded task per prompt. Run `.\tasks.ps1 check` before reporting done.
- UI work is verified in a browser with the Playwright MCP (`.mcp.json`) before reporting done.
- After each task: tick its box in the phase file's checklist and in `STATUS.md`, add a one-line log entry.
  Record architectural choices in `docs/DECISIONS.md`.
- Do not start the next phase until every success criterion of the current phase is met.

## Report format at the end of each task
Changed files · checks run and result · what is left / blockers. Keep it short.

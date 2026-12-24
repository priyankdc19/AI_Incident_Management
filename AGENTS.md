# AGENTS.md — entry point for the coding agent

You are building **IncidentPilot AI**, an agentic incident management system that investigates
real, deliberately injected failures in a small demo financial application.

## Always read at session start (and nothing else yet)
1. `AGENTS.md` (this file)
2. `docs/MASTER_PROMPT.md` — role, stack, rules
3. `STATUS.md` — current phase, next task, blockers

## Project context
- **What:** a demo financial app (System A) is broken on purpose by a fault controller. IncidentPilot (System B)
  receives the alert, investigates with MCP tools and Agentic RAG without being told the cause, proposes a fix,
  waits for human approval, executes it in the sandbox, verifies recovery, and logs everything.
- **Why:** to demonstrate and measure enterprise-style agentic incident response: multi-agent orchestration,
  MCP, RAG, memory, harness engineering, human-in-the-loop, observability and evaluation.
- **Owner:** knows Python well, a little React/TypeScript, new to Docker and LangGraph. Explain a new Docker or
  LangGraph concept in 2–3 plain sentences the first time it appears.
- **Hardware:** 16 GB RAM, integrated GPU, Windows 11 (PowerShell). Keep the whole stack near 8 GB.
- **Public repo:** `priyankdc19/AI_Incident_Management`. Write everything as if it were company work.

## How it works (read `docs/SPEC.md` for full detail)
- **Orchestration:** LangGraph graph `triage → investigate → retrieve_knowledge → diagnose →
  propose_remediation → approval (interrupt) → execute → verify → report`. Typed `IncidentState`; Postgres checkpoints.
- **Agents** are plain LangGraph nodes with versioned prompts and Pydantic outputs. LangChain is used only for model and tool adapters.
- **Alerts** are symptom-based (latency, errors, availability, backlog, data) and never name a cause. Twelve faults
  share these symptoms, so the agent must investigate; two faults have "escalate" or "do nothing" as the right answer.
- **Tools** are reached only through MCP: metrics, logs, platform (config, DB activity, changes), remediation
  (built by us, each with live and replay data sources) and one third-party server (read-only).
- **Knowledge** is Qdrant: runbooks, historical reports, verified resolutions, searched with query rewriting,
  metadata filters, iterative retrieval and citations.
- **Harness** wraps every tool call: per-agent allowlists, 15-step limit, 10 s timeout, 2 retries for transient
  errors, token and cost budget, schema validation, append-only audit log.
- **Approval** is bound to incident id, action, parameters and proposal version; it expires and cannot be replayed.
- **Improvement (optional, Phase 9):** an improvement agent reports failure patterns and opens gated PRs for prompt
  and runbook changes; the owner merges.
- **Evaluation:** recorded real fault runs (replay bundles) split into history, dev, validation and frozen test,
  plus live runs. Scored against baselines (alert-name lookup, blame latest change, ...) with confidence intervals; scores go to Langfuse.

## IMPORTANT — non-negotiable rules (single source; other docs link here)
- **IMPORTANT:** never commit secrets. Secrets live in `.env` (git-ignored); document new keys in `.env.example`.
- **IMPORTANT:** remediation runs only against the local demo app, only after a valid human approval.
- **IMPORTANT:** runtime agents must never read ground-truth labels (`datasets/**/labels.jsonl`, fault controller
  state, the `ground_truth` schema). Only the fault controller and the evaluation runner may.
- **IMPORTANT:** use real MCP connectivity; never present mocked calls as real. Replay mode is always named and logged as `replay`.
- **IMPORTANT:** no alert, log line, change event, flag name or other agent-visible text names a fault or its cause.
- **IMPORTANT:** LLMs never write evaluation evidence or labels. Evidence is recorded from real runs; labels come from the fault controller.
- **IMPORTANT:** only the fault controller mounts the Docker socket. Remediation goes through the demo admin API or the narrow restart endpoint.
- **IMPORTANT:** the test split is evaluated once, after tuning on validation only. Qdrant holds only runbooks, history-split reports and resolutions from live (non-evaluation) incidents; evaluation runs never write long-term memory.
- **IMPORTANT:** the improvement agent (Phase 9) never reads validation or test labels, never changes protected paths
  (harness, approvals, remediation, fault controller, ground truth, datasets, evaluation runner, CI, this file), and never merges.
- **IMPORTANT:** run `.\tasks.ps1 check` before reporting any task done. UI work is also verified in a browser with the Playwright MCP (`.mcp.json`).
- **IMPORTANT:** do not start the next phase until every success criterion of the current phase is met.
- One bounded task per prompt. Use `uv` only (never `pip install`). Do not add a framework without a `docs/DECISIONS.md` entry.
- After each task: tick its box in the phase file's checklist and in `STATUS.md`, add a one-line log entry,
  record architectural choices in `docs/DECISIONS.md`, and update the phase's Mermaid diagrams in `docs/diagrams/`.

## Context map — open a file only when its trigger applies
| Read this | When |
|---|---|
| `docs/prompts/PHASE_<NN>_*.md` | The active phase named in STATUS.md (only that one) |
| `docs/SPEC.md` | Behaviour questions: workflow, agent contracts, tools, approvals, evaluation |
| `docs/TECH_STACK.md` | Choosing or checking a library, tool or version |
| `docs/CODING_STANDARDS.md` | Before writing or reviewing any code |
| `docs/ARCHITECTURE.md` | Adding a service, port, folder or cross-service call |
| `docs/DECISIONS.md` | Choosing a library/approach, or before changing an earlier decision (then add a new entry) |
| `docs/DATASETS.md` (Phase 3+) | Touching dataset schemas, labels, splits or evaluation data |
| `docs/FAULTS.md` (Phase 2+) | Touching fault injection or remediation actions |
| `docs/runbooks/*.md` (Phase 4+) | Writing RAG content or remediation logic |
| `docs/diagrams/<NN>_*.md` | Updating the active phase's flowcharts after a task (read only that phase's file) |
| Source code | Find it with filename/symbol search first; open only the files the task touches |
| Official framework docs (web) | Only when an API detail must be verified |

Never load the whole repository. Never re-read a doc you already read this session unless it changed.

## Report format at the end of each task
Changed files · checks run and result · what is left / blockers. Keep it short.

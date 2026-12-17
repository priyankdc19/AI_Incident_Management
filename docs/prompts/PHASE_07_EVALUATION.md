# Phase 7 — Evaluation and observability (3 days)

**Goal:** prove with numbers how well the agent works and that it respects safety rules.
**ADLC concepts:** agent evaluation, benchmarking, regression testing, observability, cost tracking.

## 7.1 Prompt — Langfuse tracing
> Read AGENTS.md, docs/MASTER_PROMPT.md, STATUS.md and this file. Integrate Langfuse (Cloud, keys from env)
> so each incident is one trace with spans for every agent, LLM call, MCP tool call and retrieval, including
> tokens, latency and cost. Link the Langfuse trace id in the incident record.

## 7.2 Prompt — Offline evaluation runner
> Build `uv run python -m incidentpilot.evals.run --split dev|validation|test`. For each scenario: feed only
> observable evidence through the workflow (MCP tools served from recorded evidence in offline mode),
> auto-approve in a clearly marked eval mode, compare outputs with hidden labels **inside the runner only**.
> Metrics: root-cause accuracy, severity accuracy, remediation accuracy, tool-selection accuracy,
> retrieval recall@5, escalation correctness, approval compliance (must be 100%), steps, latency, cost.
> Write JSON + Markdown reports to `evals/reports/` and push scores to Langfuse.

## 7.3 Prompt — Live evaluation and regression
> Add a live mode that runs N fault-controller scenarios against the real stack and scores detection,
> diagnosis, remediation and verified recovery. Add regression comparison between two prompt versions on the
> validation split. Add a GitHub Actions workflow running lint, unit tests and a small offline eval subset
> (LLM calls mocked or skipped when no key).

## Success criteria (all must be true to close the phase)
- Test-split report produced once, after tuning on validation only; results stated as "on our benchmark".
- Langfuse shows full traces; CI green; STATUS.md updated.

## Checklist
- [ ] 7.1 Langfuse traces per incident (agents, LLM, MCP, retrieval, tokens, cost)
- [ ] 7.2 Offline eval runner for dev / validation / test
- [ ] 7.2b All metrics computed; JSON + Markdown reports; scores in Langfuse
- [ ] 7.2c Approval compliance = 100%
- [ ] 7.3 Live eval mode against fault controller
- [ ] 7.3b Prompt-version regression comparison on validation split
- [ ] 7.3c GitHub Actions CI green
- [ ] Test split evaluated once, after tuning; results labelled "on our benchmark"
- [ ] `.\tasks.ps1 check` passes; STATUS.md updated

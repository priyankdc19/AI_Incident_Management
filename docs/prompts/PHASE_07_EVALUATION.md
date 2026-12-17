# Phase 7 — Evaluation and observability (3 days)

**Goal:** prove with numbers how well the agent works and that it respects safety rules.
**ADLC concepts:** agent evaluation, benchmarking, regression testing, observability, cost tracking.
**Depends on:** Phase 6 (full workflow with harness) and the Phase 3 datasets.

## Deliverables
- Langfuse tracing: one trace per incident with spans for agents, LLM calls, MCP calls and retrievals.
- Offline evaluation runner for dev, validation and test splits, with JSON and Markdown reports in `evals/reports/`.
- Live evaluation mode and a prompt-version regression comparison.
- GitHub Actions CI workflow.

## Design notes
- **Tracing:** use the Langfuse LangChain callback where possible plus manual spans for MCP and retrieval. Store the trace id on the incident.
- **Offline mode:** the workflow reads recorded evidence through a replay MCP server that serves the scenario's evidence.
  **IMPORTANT:** it is a real MCP server, clearly named and logged as `replay`, never passed off as the live stack.
- **IMPORTANT:** hidden labels are loaded inside the runner only, after the workflow finishes, to score it. The workflow process never receives them.
- **Metrics:** root-cause accuracy, severity accuracy, remediation accuracy, tool-selection accuracy,
  retrieval recall@5, escalation correctness, approval compliance, steps, latency, cost per incident.
- **Thresholds:** run the dev split to get a baseline, then record target numbers in `docs/SPEC.md`. Approval compliance must be exactly 100%.
- **Test split:** evaluated once, after tuning on validation only. The report states "on our benchmark".
- **Live mode:** run N fault-controller scenarios; score detection time, diagnosis, remediation and verified recovery. Auto-approval only behind the eval flag.
- **Regression:** the same validation split run with prompt version A and B, with a side-by-side metrics table in the report.
- **CI:** lint, mypy, unit tests, and a small offline eval subset. With no API key, LLM calls are mocked or skipped and the report says so.

## Tasks
### 7.1 Prompt — Langfuse tracing
> Read AGENTS.md, docs/MASTER_PROMPT.md, STATUS.md and this file. Integrate Langfuse (Cloud, keys from env)
> so each incident is one trace with spans for every agent, LLM call, MCP tool call and retrieval, including
> tokens, latency and cost. Link the Langfuse trace id in the incident record.

### 7.2 Prompt — Offline evaluation runner
> Build `uv run python -m incidentpilot.evals.run --split dev|validation|test`. For each scenario: feed only
> observable evidence through the workflow (MCP tools served from recorded evidence in offline mode),
> auto-approve in a clearly marked eval mode, compare outputs with hidden labels **inside the runner only**.
> Metrics: root-cause accuracy, severity accuracy, remediation accuracy, tool-selection accuracy,
> retrieval recall@5, escalation correctness, approval compliance (must be 100%), steps, latency, cost.
> Write JSON + Markdown reports to `evals/reports/` and push scores to Langfuse.

### 7.3 Prompt — Live evaluation and regression
> Add a live mode that runs N fault-controller scenarios against the real stack and scores detection,
> diagnosis, remediation and verified recovery. Add regression comparison between two prompt versions on the
> validation split. Add a GitHub Actions workflow running lint, unit tests and a small offline eval subset
> (LLM calls mocked or skipped when no key).

## Tests
- Metric functions on hand-built cases (including wrong and partial answers).
- Runner never passes labels into the workflow (test with a spy).
- Report files are created and contain every metric.
- Eval-mode auto-approval is audited and off by default.
- CI workflow passes on a clean clone without secrets.

## Risks
- **Eval cost:** estimate cost on 5 scenarios before running a full split; cap spend with the budget setting.
- **Tuning on test:** the test split is run once. Keep a log line when it is run and refuse a second run without an explicit override.
- **Noisy results:** LLM runs vary; record temperature and seed settings, and run each scenario more than once if budget allows.
- **Overclaiming:** report accuracy "on our benchmark", with the split size next to every number.

## Success criteria (all must be true to close the phase)
- Test-split report produced once, after tuning on validation only; results stated as "on our benchmark".
- Langfuse shows full traces; CI green; STATUS.md updated.

## Checklist
- [ ] Read AGENTS.md, MASTER_PROMPT.md, STATUS.md; confirm Phase 6 is closed
- [ ] 7.1 Langfuse traces per incident (agents, LLM, MCP, retrieval, tokens, cost)
- [ ] 7.1b Trace id stored on the incident record
- [ ] 7.2 Offline eval runner for dev / validation / test
- [ ] 7.2b All metrics computed; JSON + Markdown reports; scores in Langfuse
- [ ] 7.2c Approval compliance = 100%
- [ ] 7.2d Dev baseline recorded and thresholds written into `docs/SPEC.md`
- [ ] 7.3 Live eval mode against fault controller
- [ ] 7.3b Prompt-version regression comparison on validation split
- [ ] 7.3c GitHub Actions CI green
- [ ] Test split evaluated once, after tuning; results labelled "on our benchmark"
- [ ] `.\tasks.ps1 check` passes; STATUS.md updated; one-line log entry added

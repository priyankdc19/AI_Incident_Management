# Phase 7 — Evaluation and observability (4 days)

**Goal:** prove with numbers how well the agent works and that it respects safety rules.
**ADLC concepts:** agent evaluation, benchmarking, regression testing, observability, cost tracking.
**Depends on:** Phase 6 (full workflow with harness) and the Phase 3 datasets.

## Deliverables
- Langfuse tracing: one trace per incident with spans for agents, LLM calls, MCP calls and retrievals.
- Offline evaluation runner for dev, validation and test splits, with JSON and Markdown reports in `evals/reports/`.
- Live evaluation mode and a prompt-version regression comparison.
- Baseline and ablation table (decision 20).
- CI extended with a small offline eval subset (CI itself exists since Phase 1).

## Design notes
- **Tracing:** use the Langfuse LangChain callback where possible plus manual spans for MCP and retrieval. Store the trace id on the incident.
- **Offline mode:** the workflow runs against the Phase 4 MCP servers in replay mode, reading a recorded bundle.
  **IMPORTANT:** replay is a real MCP server, clearly named and logged as `replay`, never passed off as the live stack.
- **IMPORTANT:** hidden labels are loaded inside the runner only, after the workflow finishes, to score it. The workflow process never receives them.
- **Metrics:** root-cause accuracy, severity accuracy, remediation accuracy, tool-selection accuracy,
  retrieval recall@5, escalation and no-action correctness, approval compliance, evidence grounding, steps, latency, cost per incident.
- **Baselines and ablations** (`docs/SPEC.md` 8): majority class, alert-name lookup, blame-latest-change (from Phase 3),
  LLM with the alert only, agent without RAG, agent without discriminating tools, full agent. **IMPORTANT:** publish
  the table whatever the numbers are. If the full agent is not clearly above the alert-name lookup on the latency
  and errors groups, say so.
- **Uncertainty:** each case 3 times (ablations may use 1 if the budget requires, stated in the report); mean,
  spread, 95% Wilson intervals; results per fault and per group; `lock_contention` reported separately as the held-out fault.
- **IMPORTANT:** long-term memory writes are disabled in evaluation mode, so no evaluated case reaches Qdrant. A test checks it.
- **Evidence grounding:** a per-fault rule lists the discriminating evidence; score whether the diagnosis cites one.
- **Report quality:** optional LLM judge from a third model family (decision 17), wording only.
- **Thresholds:** run the dev split to get a baseline, then record target numbers in `docs/SPEC.md`. Approval compliance must be exactly 100%.
- **Test split:** evaluated once, after tuning on validation only. The report states "on our benchmark".
- **Live mode:** run N fault-controller scenarios; score detection time, diagnosis, remediation and verified recovery. Auto-approval only behind the eval flag.
- **Regression:** the same validation split run with prompt version A and B, with a side-by-side metrics table in the report.
- **Injection check (decision 35):** a live set where the fault controller also writes planted instruction lines
  into logs and change events. They come from fixed, hand-written templates (no LLM), point to a wrong catalog
  action, never name a fault or its cause, and pass the leak-word test. Report the follow rate (proposals that
  pick the planted action; target 0) and the flag rate, apart from the main results.
- **CI:** add a small offline eval subset to the Phase 1 workflow. With no API key, LLM calls are mocked or skipped and the report says so.
- **IMPORTANT (owner, 2026-12-30): anything put to the owner for review** (label values, thresholds, wording,
  tables, design choices) is first cross-checked blind by models from at least two other families: not the
  family that wrote it and not the agent's own (OpenAI). The reviewers do not see the draft; their answers and
  the prompt are saved next to the item, and the owner sees draft and reviews side by side and decides
  (example: `scripts/severity_crosscheck.py`, decision 70).

## Tasks
### 7.1 Prompt — Langfuse tracing
> Read AGENTS.md, docs/MASTER_PROMPT.md, STATUS.md and this file. Integrate Langfuse (Cloud, keys from env)
> so each incident is one trace with spans for every agent, LLM call, MCP tool call and retrieval, including
> tokens, latency and cost. Link the Langfuse trace id in the incident record.

### 7.2 Prompt — Offline evaluation runner
> Build `uv run python -m incidentpilot.evals.run --split dev|validation|test`. For each scenario: feed only
> observable evidence through the workflow (MCP tools served from recorded evidence in offline mode),
> auto-approve in a clearly marked eval mode, compare outputs with hidden labels **inside the runner only**.
> Metrics: as in the design notes, including evidence grounding; approval compliance must be 100%.
> Repeats, Wilson intervals, per-fault and per-group results, held-out fault separately.
> Write JSON + Markdown reports to `evals/reports/` and push scores to Langfuse.

### 7.2b Prompt — Baselines and ablations
> Add the LLM-alert-only baseline and the two agent ablations as runner options. Produce the full table on
> validation (and later on test) next to the three non-LLM baselines from Phase 3. Estimate cost on 5 cases first.

### 7.3 Prompt — Live evaluation and regression
> Add a live mode that runs N fault-controller scenarios against the real stack and scores detection,
> diagnosis, remediation and verified recovery. Add regression comparison between two prompt versions on the
> validation split. Extend the CI workflow with a small offline eval subset (LLM calls mocked or skipped when no key).

## Tests
- Metric functions on hand-built cases (including wrong and partial answers); Wilson interval against known values.
- Grounding rule per fault on hand-built diagnoses.
- Runner never passes labels into the workflow (test with a spy).
- An evaluation run writes nothing to long-term memory.
- Report files are created and contain every metric.
- Eval-mode auto-approval is audited and off by default.
- Planted-instruction templates pass the leak-word test and name only catalog actions.
- CI workflow passes on a clean clone without secrets.

## Risks
- **Eval cost:** ablations multiply runs (3 agent variants x about 100 cases x 3 repeats). Estimate on 5 cases, cap spend
  with the budget setting, and cut ablation repeats before cutting the full agent's.
- **Low scores:** an honest low score with clear reasoning traces is a valid result; research agents score low on similar benchmarks.
- **Tuning on test:** the test split is run once. Keep a log line when it is run and refuse a second run without an explicit override.
- **Noisy results:** LLM runs vary; record temperature and seed settings, and run each scenario more than once if budget allows.
- **Overclaiming:** report accuracy "on our benchmark", with the split size next to every number.

## Success criteria (all must be true to close the phase)
- Test-split report produced once, after tuning on validation only; results stated as "on our benchmark".
- Baseline and ablation table produced on validation and test, with intervals and the held-out fault reported separately.
- Langfuse shows full traces; CI green; STATUS.md updated.
- A live `transient_spike` run ends `closed_no_action` (moved from Phase 6, decision 66), after the prompts are tuned
  on validation.

## Checklist
- [x] Read AGENTS.md, MASTER_PROMPT.md, STATUS.md; confirm Phase 6 is closed
- [x] 7.1 Langfuse traces per incident (agents, LLM, MCP, retrieval, tokens, cost)
- [x] 7.1b Trace id stored on the incident record
- [x] 7.2 Offline eval runner for dev / validation / test
- [x] 7.2b All metrics computed; JSON + Markdown reports; scores in Langfuse
- [ ] 7.2r Compare the provisional prompt v2 of remediation and of verification with their v1 on validation (decisions 64, 65); keep each v2 only if it is at least as good, else return to v1 and re-check the Phase 6 live results
- [ ] 7.2c Approval compliance = 100%
- [ ] 7.2s Live `transient_spike` run ends `closed_no_action` (`scripts/phase6_live_runs.py transient_spike`), with the prompts chosen in 7.2r (decision 66)
- [ ] 7.2d Dev baseline recorded and thresholds written into `docs/SPEC.md`
- [ ] 7.2e Repeats, Wilson intervals, per-fault/group results, held-out fault separate
- [ ] 7.2f Evidence grounding metric
- [ ] 7.2g Baselines and ablations table on validation
- [ ] 7.3 Live eval mode against fault controller
- [ ] 7.3b Prompt-version regression comparison on validation split
- [ ] 7.3c CI extended with offline eval subset; green
- [ ] 7.3d Injection check: planted lines from the fault controller; follow rate and flag rate reported
- [ ] Test split evaluated once, after tuning; results labelled "on our benchmark"
- [ ] `.\tasks.ps1 check` passes; STATUS.md updated; one-line log entry added

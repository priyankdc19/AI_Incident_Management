# Phase 9 — Improvement agent (optional, 3–4 days)

**Goal:** an agent that studies IncidentPilot's own runs, tells the owner where it fails and why, and proposes
gated improvements that a person reviews and merges.
**ADLC concepts:** eval-driven development, failure analysis, controlled self-improvement, human-in-the-loop for changes to the agent itself.
**Depends on:** Phase 7 (evaluation runner, prompt-version regression comparison, Langfuse traces) and Phase 8.
Build it only after Phases 1–8 meet their success criteria. If time runs short, this phase is dropped first.

## Deliverables
- `services/incidentpilot` improvement graph (LangGraph), run with `uv run python -m incidentpilot.improve`.
- A failure-analysis report in `evals/improvement/<date>.md`.
- Proposals as a git branch and pull request: new prompt version files, runbook edits, tool-description edits,
  and allowlisted settings, each with before/after validation scores.
- A protected-paths check in CI.

## Design notes
- **Naming:** "improvement agent", not "self-healing". IncidentPilot heals the demo app; this agent improves IncidentPilot.
- **When it runs:** on demand, after an evaluation batch on the dev split, plus any live incidents. Never after a single run;
  one run is mostly noise.
- **IMPORTANT — what it may read:** traces, outputs and scores of dev-split and live runs, and dev labels (dev exists for tuning).
  It never reads validation or test labels, and never reads the frozen test split. The validation split is used only through
  the Phase 7 comparison, which returns aggregate scores, not cases.
- **Steps:** collect failed and low-confidence dev runs → group them into failure patterns (for example "confused
  `db_connection_leak` with `api_concurrency_limit_too_low` in 7 of 12 cases; never called `get_db_activity`") → for each pattern, link
  example traces and propose one change → run the validation comparison for each proposal → write the report → open a branch and PR.
- **What it may change:** `services/incidentpilot/prompts/**` (as a new version file only, never editing an old one),
  `docs/runbooks/**`, MCP tool descriptions, and a small allowlist of settings (for example retrieval top-k, investigate loop
  bound within harness limits). Any other change is written in the report as a suggestion for the owner to apply.
- **IMPORTANT — what it may never change:** the harness, approval and audit code, the remediation server, the demo app,
  the fault controller, ground truth, datasets, the evaluation runner and its metrics, CI configuration, and `AGENTS.md`.
  A CI check fails any PR from an improvement branch that touches a path outside the allowed list.
- **Gate:** a proposal is kept only if it beats the current version on the validation split (Phase 7 comparison) beyond the
  confidence interval, and approval compliance stays at 100%. Rejected proposals are still listed in the report with their scores.
- **Human approval:** the agent opens a PR and stops. **IMPORTANT:** it never merges, never pushes to `main`, and never
  runs the test split. The owner reviews and merges.
- **Overfitting guard:** limit validation comparisons per cycle (for example 3 proposals), and log every comparison run,
  so the validation split is not used as a training set by many small trials.
- **Model:** the agent's own OpenRouter model, or the generator family (decision 17); record the choice.
- **Tracing:** each improvement cycle is one Langfuse trace.
- **IMPORTANT (owner, 2026-12-30): anything put to the owner for review** (label values, thresholds, wording,
  tables, design choices) is first cross-checked blind by models from at least two other families: not the
  family that wrote it and not the agent's own (OpenAI). The reviewers do not see the draft; their answers and
  the prompt are saved next to the item, and the owner sees draft and reviews side by side and decides
  (example: `scripts/severity_crosscheck.py`, decision 70).

## Tasks
### 9.1 Prompt — Failure analysis and report
> Read AGENTS.md, docs/MASTER_PROMPT.md, STATUS.md and this file. Build the improvement graph's first half:
> collect dev-split and live runs, group failures into patterns with example traces and counts, and write the report.
> It must refuse to load validation or test labels (test it).

### 9.2 Prompt — Proposals and the validation gate
> Generate at most 3 proposals per cycle within the allowed paths, run the Phase 7 validation comparison for each,
> keep only those that pass the gate, and add before/after scores to the report.

### 9.3 Prompt — Branch, PR and protected paths
> Write kept proposals to a new branch and open a PR with the report (GitHub CLI). Add the CI protected-paths check
> for improvement branches. The agent never merges.

## Tests
- Loading validation or test labels from the improvement agent fails (negative test).
- A proposal touching a protected path is rejected by the agent and by the CI check (negative tests).
- A proposal that does not beat the current version is not committed.
- Existing prompt version files are never modified; new versions are added.
- More than the per-cycle limit of comparisons is refused.
- The agent has no code path that merges or pushes to `main`.

## Risks
- **Overfitting to validation:** the comparison limit and the logged comparisons reduce it; the frozen test split stays the final judge.
- **Gaming the metrics:** the agent cannot change metrics, the runner or datasets (protected paths).
- **Cost:** each comparison runs the validation split; estimate before a cycle and cap with the budget setting.
- **Noisy patterns:** require a minimum count per pattern (for example 3 runs) before proposing a change.

## Success criteria (all must be true to close the phase)
- One full cycle on real dev runs produces a report with failure patterns and at least one gated proposal (kept or rejected, with scores).
- A PR is opened and reviewed by the owner; all negative tests pass; the CI protected-paths check works.
- STATUS.md updated.

## Checklist
- [ ] Read AGENTS.md, MASTER_PROMPT.md, STATUS.md; confirm Phase 8 is closed
- [ ] 9.1 Failure analysis groups dev/live failures into patterns with example traces
- [ ] 9.1b Report written; validation/test label access refused (test passes)
- [ ] 9.2 Up to 3 proposals per cycle within allowed paths
- [ ] 9.2b Validation-comparison gate; compliance stays 100%; rejected proposals reported
- [ ] 9.3 Branch + PR opened via GitHub CLI; agent never merges
- [ ] 9.3b CI protected-paths check for improvement branches
- [ ] One full cycle run and reviewed by the owner
- [ ] `.\tasks.ps1 check` passes; STATUS.md updated; one-line log entry added

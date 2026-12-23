# Phase 3 — Fault campaign and datasets (4 days plus overnight runs)

**Goal:** an evaluation dataset made of recorded real fault runs, correctly labelled by construction, split
without leakage, and shown to be hard for simple baselines.
**ADLC concepts:** dataset engineering, ground truth, leakage prevention, evaluation design.
**Depends on:** Phase 2 (12 faults passing their checks, noise generator, variants from a seed).

Targets: a **24-run pilot** (2 per fault) first, then about **240 runs**: 80 history, 60 dev, 40 validation,
60 frozen test. Labels come from the fault controller, never from an LLM. LLMs never write evidence.

## Deliverables
- `docs/DATASETS.md`: bundle and label schemas, split strategy, sizes, quality criteria, LLM usage rules.
- `datasets/` package: campaign runner, bundle writer, splitter, validators, history-report generator, baselines.
- `datasets/output/` (git-ignored) with bundles; committed manifests, `quality_report.md` and a SHA-256 manifest for the test split.
- Bundles published as a GitHub release asset so a fresh clone can reproduce the evaluation.

## Design notes
- **Campaign runner:** loops over fault x variant x noise seed. Each run: reset to healthy, start `variable`
  load and noise, inject, wait for the alert (with a deadline), record, revert, wait until healthy. Discarded runs
  (no alert, no clean recovery) are logged with a reason and counted in the quality report. Resumable after a crash.
- **Campaign profile:** a compose profile that stops services not needed for recording, and shorter scrape and
  alert `for:` durations if that does not change which alert fires. Measure one run first; expect 4–6 minutes per run.
- **Bundle content:** the raw data every MCP tool would read for a window around the alert (Prometheus series for
  the allowlisted queries, log lines, change events, config snapshots, DB activity samples, the alert payload).
  Tools compute their outputs from this in replay mode (decision 15), so replay output matches live output.
- **IMPORTANT:** labels (`expected_root_cause`, `expected_proposal`, fault type, variant) live in a separate
  `labels.jsonl`. A leakage test greps every bundle for fault names, cause strings and the word "inject".
- **Splits by seed group:** no recorded run appears in two splits. `lock_contention` appears only in test.
  History runs are the only source for RAG history reports.
- **History reports:** an OpenRouter generator model turns each history run (bundle plus label) into a short
  postmortem (summary, timeline, evidence, root cause, fix, prevention), with Qdrant metadata. Some reports describe
  a wrong first hypothesis that was corrected, as real postmortems do. Rules in decision 17: different model family
  from the agent, model id and prompt pinned, outputs stored, 10-item pilot with cost measured before the bulk run.
- **Non-LLM baselines here:** majority class, alert-name lookup (learned on dev), blame-latest-change. They need no
  agent, so they give an early benchmark validity check (see success criteria).

## Tasks
### 3.1 Prompt — Dataset design (design only)
> Read AGENTS.md, docs/MASTER_PROMPT.md, STATUS.md and this file. Write `docs/DATASETS.md`: bundle schema,
> label schema, split strategy (seed groups, held-out fault), sizes, quality criteria and LLM usage rules.
> Put the action catalog in one source file shared by the harness, remediation server and datasets.

### 3.2 Prompt — Campaign runner and pilot
> Implement the campaign runner and bundle writer as described. Run the 24-run pilot, measure the time per run,
> and report discards. Owner reviews a few bundles to check they look like the live system.

### 3.3 Prompt — Splits, validation, baselines, freeze
> Implement splitting and validators: schema validity, no run in two splits, held-out fault only in test, leakage
> test, action codes in catalog. Implement the three non-LLM baselines and run them on the pilot, then on dev.
> Produce `datasets/reports/quality_report.md` and freeze the test split with a SHA-256 manifest.

### 3.4 Prompt — Full campaign and history reports
> Run the full campaign overnight in batches. Pilot the generator model on 10 history runs (measure cost and
> review), then generate history reports for all history runs. Publish bundles as a release asset.

## Tests
- Bundle and label schemas validate; labels never appear in bundles (leakage test).
- No run id in two splits; `lock_contention` only in test; history reports only from history runs.
- Every action code exists in the catalog.
- Manifest checksum changes if any test-split file changes.
- Baseline functions on hand-built cases.

## Risks
- **Machine time:** about 20 hours for 240 runs. Batch overnight; the runner is resumable.
- **Flaky runs on Docker Desktop:** discard and log; if more than 15% are discarded, fix the cause first.
- **Benchmark still too easy:** the validity check below catches it; go back to Phase 2 and add overlap or noise.
- **Bundle size:** keep windows tight; bundles stay out of git.

## Success criteria (all must be true to close the phase)
- Pilot passes all validators; owner has looked at a sample of bundles.
- **Validity check on dev:** alert-name lookup and blame-latest-change each score at most 40% root-cause accuracy
  on the latency and errors groups.
- Full campaign recorded; discard rate reported; test split frozen with checksum; history reports generated; STATUS.md updated.

## Checklist
- [x] Read AGENTS.md, MASTER_PROMPT.md, STATUS.md; confirm Phase 2 is closed
- [x] 3.1 `docs/DATASETS.md`: schemas, splits, sizes, quality criteria, LLM rules
- [x] 3.1b Single action-catalog source file
- [x] 3.2 Campaign runner + bundle writer; time per run measured
- [x] 3.2b 24-run pilot recorded; owner reviewed a sample
- [x] 3.3 Split, leakage, catalog and held-out validators pass
- [x] 3.3b Non-LLM baselines implemented; validity check passes on dev
- [x] 3.3c Quality report; test split frozen with SHA-256 manifest
- [x] 3.4 Full campaign recorded (discard rate reported)
- [x] 3.4b Generator model pinned after a 10-item cost pilot; history reports generated
- [ ] 3.4c Bundles published as a release asset
- [ ] `.\tasks.ps1 check` passes; STATUS.md updated; one-line log entry added

# Phase 3 — Dataset generator and validator (3 days)

**Goal:** reproducible, correctly labeled incident data for RAG memory and for evaluation.
**ADLC concepts:** dataset engineering, ground truth, leakage prevention, evaluation design.
**Depends on:** Phase 2 (fault types, expected causes and actions, live capture).

Targets: start with **30 pilot incidents**, then scale to ~150 historical, 100 development,
30 validation, 30 frozen test. Labels come from scenario specs, never from an LLM.

## Deliverables
- `docs/DATASETS.md` with schemas, taxonomy, action catalog, split strategy and quality criteria.
- `datasets/` package: scenario templates, evidence generator, report generator, split and validation tools.
- `datasets/output/` (git-ignored) with generated data; committed manifests and `quality_report.md`.
- A frozen test split with a SHA-256 manifest.

## Design notes
- **Three record types:** scenario (template id, family, parameters, difficulty), observable evidence
  (alert, log lines, metric series, recent changes, distractors) and hidden labels (root cause, severity,
  correct action, evidence ids that matter). Labels live in a separate `labels.jsonl`.
- **IMPORTANT:** evidence files must never contain label text. A leakage test greps evidence for every label string and action code.
- **Taxonomy:** root causes map one-to-one to the fault types (service down, pool exhaustion, bad worker config)
  plus extra families for historical variety (for example slow query, bad deploy, disk full). Extra families are
  data-only; only the three fault types run live.
- **Action catalog:** the same action codes the harness and remediation server will use. One source file, imported by all three.
- **Splits:** by template family, so no family appears in two splits. Difficulty levels (easy, medium, hard) are balanced across splits.
- **Determinism:** seeded generation; same seed gives byte-identical output.
- **Live capture:** a script runs a Phase 2 fault, records real Prometheus and Loki evidence, and saves it as a `controlled_fault_injection` record.
- **LLM use:** optional narrative text only, never labels. Ollama or OpenRouter, clearly marked in the record.

## Tasks
### 3.1 Prompt — Dataset architecture (design only)
> Read AGENTS.md, docs/MASTER_PROMPT.md, STATUS.md and this file. Write `docs/DATASETS.md`: Pydantic
> schemas (scenario, observable evidence, hidden labels), root-cause taxonomy, remediation action catalog
> (must match the actions the harness will allow), difficulty levels, split-by-scenario-family strategy,
> and quality acceptance criteria. Do not write the generator yet.

### 3.2 Prompt — Scenario and evidence generator
> In `datasets/` implement a deterministic generator (Python, Faker, Pydantic, seeded) that produces
> scenarios from templates and turns each into observable evidence: alert, logs, metrics, recent changes,
> plus plausible distracting signals. Hidden labels go to a separate `labels.jsonl`.
> Tests: same seed → identical output; evidence never contains label text.

### 3.3 Prompt — Historical reports and live capture
> Convert validated scenarios into post-incident reports (summary, timeline, evidence, root cause,
> remediation, prevention) as Qdrant-ready documents with metadata. Optional Ollama/LLM narrative text, but labels
> stay from the spec. Add a capture script that runs a Phase 2 fault, records real Prometheus/Loki evidence,
> and saves it as a `controlled_fault_injection` historical record.

### 3.4 Prompt — Splits, validation, freeze
> Split by template family (no family appears in two splits). Validate with pytest: schema validity,
> no duplicates/near-duplicates, label consistency, no label leakage, action codes in catalog.
> Produce `datasets/reports/quality_report.md`. Freeze the test split with a SHA-256 manifest.
> One command: `uv run python -m datasets.generate --pilot` and `--full --seed 42`.

## Tests
- Same seed gives identical output; a different seed gives different output.
- Leakage: no label string or action code appears in any evidence file.
- Every action code exists in the catalog; every record validates against its Pydantic schema.
- No template family in two splits; near-duplicate check passes.
- Manifest checksum changes if any test-split file changes.

## Risks
- **Unrealistic data:** hand-review at least 10% of the pilot and compare with a real capture.
- **Leakage through style:** templates that always mention the cause word in a log line. The leakage test plus manual review covers this.
- **Overfitting to templates:** keep distractors and difficulty levels so evaluation is not trivial.
- **Scale creep:** do not generate the full set until the pilot passes.

## Success criteria (all must be true to close the phase)
- 30-incident pilot passes all quality checks; owner reviews at least 10% by hand.
- Full generation reproducible from seed; test split frozen with checksum; STATUS.md updated.

## Checklist
- [ ] Read AGENTS.md, MASTER_PROMPT.md, STATUS.md; confirm Phase 2 is closed
- [ ] 3.1 `docs/DATASETS.md`: schemas, taxonomy, action catalog, split strategy, quality criteria
- [ ] 3.1b Single action-catalog source file shared with harness and remediation server
- [ ] 3.2 Deterministic scenario + evidence generator; seed reproducibility test
- [ ] 3.2b Labels stored separately; leakage test passes
- [ ] 3.3 Historical report generator (Qdrant-ready documents)
- [ ] 3.3b Live capture script records a real fault run
- [ ] 3.4 Split by template family; dedup + schema + catalog checks
- [ ] 3.4b Quality report generated; test split frozen with SHA-256 manifest
- [ ] 30-incident pilot passes; owner hand-reviewed ≥ 10%
- [ ] Full set generated with `--full --seed 42`
- [ ] `.\tasks.ps1 check` passes; STATUS.md updated; one-line log entry added

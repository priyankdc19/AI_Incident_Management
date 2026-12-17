# Phase 3 — Dataset generator and validator (3 days)

**Goal:** reproducible, correctly labeled incident data for RAG memory and for evaluation.
**ADLC concepts:** dataset engineering, ground truth, leakage prevention, evaluation design.

Targets: start with **30 pilot incidents**, then scale to ~150 historical, 100 development,
30 validation, 30 frozen test. Labels come from scenario specs, never from an LLM.

## 3.1 Prompt — Dataset architecture (design only)
> Read AGENTS.md, docs/MASTER_PROMPT.md, STATUS.md and this file. Write `docs/DATASETS.md`: Pydantic
> schemas (scenario, observable evidence, hidden labels), root-cause taxonomy, remediation action catalog
> (must match the actions the harness will allow), difficulty levels, split-by-scenario-family strategy,
> and quality acceptance criteria. Do not write the generator yet.

## 3.2 Prompt — Scenario and evidence generator
> In `datasets/` implement a deterministic generator (Python, Faker, Pydantic, seeded) that produces
> scenarios from templates and turns each into observable evidence: alert, logs, metrics, recent changes,
> plus plausible distracting signals. Hidden labels go to a separate `labels.jsonl`.
> Tests: same seed → identical output; evidence never contains label text.

## 3.3 Prompt — Historical reports and live capture
> Convert validated scenarios into post-incident reports (summary, timeline, evidence, root cause,
> remediation, prevention) as Qdrant-ready documents with metadata. Optional Ollama/LLM narrative text, but labels
> stay from the spec. Add a capture script that runs a Phase 2 fault, records real Prometheus/Loki evidence,
> and saves it as a `controlled_fault_injection` historical record.

## 3.4 Prompt — Splits, validation, freeze
> Split by template family (no family appears in two splits). Validate with pytest: schema validity,
> no duplicates/near-duplicates, label consistency, no label leakage, action codes in catalog.
> Produce `datasets/reports/quality_report.md`. Freeze the test split with a SHA-256 manifest.
> One command: `uv run python -m datasets.generate --pilot` and `--full --seed 42`.

## Success criteria (all must be true to close the phase)
- 30-incident pilot passes all quality checks; owner reviews at least 10% by hand.
- Full generation reproducible from seed; test split frozen with checksum; STATUS.md updated.

## Checklist
- [ ] 3.1 `docs/DATASETS.md`: schemas, taxonomy, action catalog, split strategy, quality criteria
- [ ] 3.2 Deterministic scenario + evidence generator; seed reproducibility test
- [ ] 3.2b Labels stored separately; leakage test passes
- [ ] 3.3 Historical report generator (Qdrant-ready documents)
- [ ] 3.3b Live capture script records a real fault run
- [ ] 3.4 Split by template family; dedup + schema + catalog checks
- [ ] 3.4b Quality report generated; test split frozen with SHA-256 manifest
- [ ] 30-incident pilot passes; owner hand-reviewed ≥ 10%
- [ ] `.\tasks.ps1 check` passes; STATUS.md updated

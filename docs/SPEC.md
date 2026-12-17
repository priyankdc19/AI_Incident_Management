# Specification — IncidentPilot AI

The product specification. `docs/ARCHITECTURE.md` shows the layout and flow, `docs/TECH_STACK.md` lists
the technologies, and `docs/prompts/PHASE_*.md` list the build tasks. This file says **what the system must do**
and how we will know it does it. Dataset details move to `docs/DATASETS.md` (Phase 3) and fault details to
`docs/FAULTS.md` (Phase 2).

## 1. Problem and goals
- **Problem:** when a production service breaks, engineers lose time gathering metrics, logs and history
  before they can even form a hypothesis, and risky fixes are applied under pressure.
- **Goal:** a system that detects a failure, investigates it with real tools without being told the cause,
  proposes a fix from an approved catalog, waits for a human decision, executes only what was approved,
  verifies recovery independently, and records everything for audit and learning.
- **Goal:** results are measured, on held-out data and on live injected faults, and reported honestly as "on our benchmark".
- **Goal:** the code is clean enough to be shared publicly on GitHub and reviewed as company work.

## 2. Non-goals
- Not connected to real infrastructure; every fault and every fix happens in the local demo sandbox.
- No autonomous remediation. A person always approves.
- No claim of general incident-response accuracy beyond the benchmark.
- Authentication, multi-tenancy and real monitoring integrations are roadmap items (Phase 8 README), not built.

## 3. Rules that always hold
- **IMPORTANT:** remediation runs only against the local demo app and only after a valid human approval.
- **IMPORTANT:** runtime agents never read ground truth: `datasets/**/labels.jsonl`, the fault controller state or the `ground_truth` schema.
- **IMPORTANT:** every executed action has an audit record; no action runs without one.
- **IMPORTANT:** secrets live in `.env` only, are documented in `.env.example`, and are never logged.
- Real MCP connectivity only; mocked tool calls are never presented as real.

## 4. System components
- **System A, demo financial app:** Financial Data API (FastAPI), background worker, Postgres `demo_app`, Prometheus metrics, JSON logs to Loki.
- **Fault controller:** admin API that injects and reverts faults and stores ground truth where agents cannot read it.
- **System B, IncidentPilot:** alert intake API, LangGraph workflow, MCP client, RAG module, harness, approval API, memory, evaluation runner.
- **MCP servers:** metrics, logs, remediation, plus one third-party server consumed read-only.
- **Dashboard:** React app with five views for operators.

## 5. Functional specification

### 5.1 Incident workflow (LangGraph)
1. `POST /alerts` receives an Alertmanager webhook and creates an incident with an `IncidentState`.
2. **Triage** classifies severity (`sev1` to `sev4`) and category (for example `availability`, `latency`, `batch`).
3. **Investigate** calls MCP tools for metrics, logs and recent changes. If evidence is insufficient it loops, bounded by the step limit.
4. **Retrieve knowledge** runs Agentic RAG over runbooks, historical reports and verified resolutions.
5. **Diagnose** outputs a root-cause hypothesis with cited evidence, separating confirmed facts from hypotheses, plus a confidence score. Low confidence escalates to a human.
6. **Propose remediation** picks one action from the action catalog with parameters, risk and expected effect.
7. **Approval** pauses the graph with a LangGraph `interrupt`. A person approves, rejects or requests revision.
8. **Execute** goes through the harness to the remediation MCP server, which verifies the approval token itself.
9. **Verify** re-measures with independent queries (not the signals used to diagnose). Outcome is `resolved` or `escalated`.
10. **Report** writes the incident report. Verified resolutions are stored as long-term memory.

### 5.2 Agent contracts
- Every agent returns a Pydantic model; a parse failure is retried once, then escalated.
- Prompts are versioned files in `services/incidentpilot/prompts/<agent>/v<N>.md`; changing a version needs a validation-split comparison.
- Each agent receives only the context it needs (context engineering), never the whole state.
- Tool allowlists: triage has none; investigation reads metrics, logs and changes; knowledge reads Qdrant;
  diagnosis has no tools; remediation lists actions; **only the execution step may call `execute_action`**; verification reads metrics and logs.

### 5.3 MCP tool catalog
- **metrics:** `get_service_metrics`, `query_promql` (allowlisted queries only), `get_active_alerts`.
- **logs:** `search_logs`, `get_error_patterns`.
- **remediation:** `list_actions`, `execute_action` (refuses without a valid approval token).
- **changes:** `get_recent_changes` (deployments and config history from the demo app).
- Every tool has typed inputs and outputs, a timeout and structured errors.

### 5.4 Fault types and remediation action catalog (initial)
- `api_down`: the API container stopped. Fix: restart the service.
- `db_pool_exhaustion`: tiny DB pool causes latency and timeouts. Fix: restore the pool size setting.
- `batch_failure`: invalid worker config makes jobs fail. Fix: restore the last known good worker config.
- The catalog is the single list of allowed actions. The harness, the remediation server and the datasets must all use the same codes.

### 5.5 Approval states
- States: `pending`, `approved`, `rejected`, `revision_requested`, `expired`, `consumed`.
- An approval is bound to incident id, action, parameters and proposal version, and expires (default 15 minutes).
- Changing the proposal invalidates the approval. A consumed approval cannot be replayed (idempotency key).

### 5.6 Memory
- **Short-term:** LangGraph checkpoints in Postgres, so a workflow resumes after a restart.
- **Long-term:** a verified, approved resolution is stored in Postgres and indexed in Qdrant with `source_type=verified_resolution`.
- Test-split documents are never indexed.

## 6. Data specification (summary)
- **Incident:** id, alert payload, state, timeline of steps, diagnosis, proposal, approval, outcome, Langfuse trace id.
- **Evidence item:** source (metric, log, change, document), query, result summary, timestamp, citation id.
- **Approval:** id, incident id, action, parameters, proposal version, status, decider, comment, expiry.
- **Audit record (append-only):** who, what, arguments, result, timestamp, incident id, approval id.
- **Ground truth run:** run id, fault type, parameters, previous values, timestamps, expected root cause, expected remediation. Readable only by the fault controller and the evaluation runner.
- **Datasets:** about 30 pilot incidents, then roughly 150 historical, 100 development, 30 validation and 30 frozen test. Split by template family. Full schemas live in `docs/DATASETS.md`.

## 7. Non-functional specification
- **Safety:** harness limits per incident: 15 steps, 10 s per tool call, 2 retries for transient errors only, and a token and cost budget. Breaching a limit ends the run safely or escalates.
- **Security:** least-privilege DB roles (the IncidentPilot role cannot read `ground_truth`), API key on the fault controller, no secrets in logs or fixtures, allowlisted PromQL.
- **Resources:** whole stack about 8 GB RAM, demo stack near 5 GB, memory limit on every container.
- **Reliability:** every external call has a timeout; faults are reversible and idempotent with an auto-revert timeout.
- **Observability:** structured JSON logs (`service`, `level`, `message`, `incident_id` or `trace_id`) and one Langfuse trace per incident.
- **Quality:** `.\tasks.ps1 check` passes before any task is reported done; UI work is verified with the Playwright MCP.

## 8. Evaluation specification
- **Offline runner:** `uv run python -m incidentpilot.evals.run --split dev|validation|test`. Agents see observable evidence only; the runner compares with hidden labels internally.
- **Metrics:** root-cause accuracy, severity accuracy, remediation accuracy, tool-selection accuracy, retrieval recall@5, escalation correctness, approval compliance, steps, latency, cost.
- **Pass rule:** approval compliance must be 100%. Other thresholds are set after the first dev-split baseline and recorded here (target: set in Phase 7).
- **Test split:** evaluated once, after tuning on validation only, and labelled "on our benchmark".
- **Live mode:** N fault-controller runs against the real stack scoring detection, diagnosis, remediation and verified recovery.
- **Regression:** two prompt versions are compared on the validation split; CI runs lint, unit tests and a small offline subset.

## 9. Acceptance (project level)
- A fresh clone plus README steps reproduces the full demo: fault, alert, investigation, approval, fix, verified recovery.
- All negative safety tests pass (no, expired, rejected, mismatched or replayed approval means no execution).
- Evaluation reports exist for validation and the frozen test split, with traces visible in Langfuse.

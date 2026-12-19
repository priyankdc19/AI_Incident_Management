# Specification — IncidentPilot AI

The product specification. `docs/ARCHITECTURE.md` shows the layout and flow, `docs/TECH_STACK.md` lists
the technologies, and `docs/prompts/PHASE_*.md` list the build tasks. This file says **what the system must do**
and how we will know it does it. Dataset details move to `docs/DATASETS.md` (Phase 3) and fault mechanics to
`docs/FAULTS.md` (Phase 2).

## 1. Problem and goals
- **Problem:** when a production service breaks, engineers lose time gathering metrics, logs and history
  before they can even form a hypothesis, and risky fixes are applied under pressure.
- **Goal:** a system that detects a failure, investigates it with real tools without being told the cause,
  proposes a fix from an approved catalog (or decides not to act), waits for a human decision, executes only
  what was approved, verifies recovery independently, and records everything for audit and learning.
- **Goal:** results are measured against simple baselines, on recorded real fault runs and on live injected
  faults, and reported honestly as "on our benchmark".
- **Goal:** the code is clean enough to be shared publicly on GitHub and reviewed as company work.

## 2. Non-goals and limitations
- Not connected to real infrastructure; every fault and every fix happens in the local demo sandbox.
- No autonomous remediation. A person always approves.
- One small application, synthetic faults on real code, no human coordination aspects. No claim of general
  incident-response accuracy beyond the benchmark. The README states these limitations.
- Authentication, multi-tenancy and real monitoring integrations are roadmap items, not built.

## 3. Rules that always hold
The non-negotiable rules live in one place: the IMPORTANT list in `AGENTS.md`. This spec does not repeat them.

## 4. System components
- **System A, demo financial app:** Financial Data API (FastAPI), background worker (settlement and
  reconciliation jobs), Postgres `demo_app`, an admin API for catalog actions, Prometheus metrics, JSON logs.
- **FX provider stub:** a tiny external-dependency service the API calls for exchange rates; faults can slow it or make it fail.
- **Fault controller:** admin API that injects and reverts faults, generates background noise, stores ground
  truth where agents cannot read it, and hosts the narrow container-restart endpoint (section 5.4).
- **System B, IncidentPilot:** alert intake API, LangGraph workflow, MCP client, RAG module, harness, approval API, memory, evaluation runner.
- **MCP servers:** metrics, logs, platform (read-only) and remediation, plus one third-party server consumed read-only.
  Every tool reads through a data-source interface with a live and a replay implementation (section 5.3).
- **Dashboard:** React app with five views for operators.

## 5. Functional specification

### 5.1 Incident workflow (LangGraph)
1. `POST /alerts` receives an Alertmanager webhook and creates an incident with an `IncidentState`.
2. **Triage** classifies severity (`sev1` to `sev4`) and the affected signal (availability, errors, latency, backlog, data).
3. **Investigate** calls MCP tools. If evidence is insufficient it loops, bounded by the step limit.
4. **Retrieve knowledge** runs Agentic RAG over runbooks, historical reports and verified resolutions.
5. **Diagnose** outputs a root-cause hypothesis with cited evidence, separating confirmed facts from hypotheses,
   **lists the alternative causes it ruled out and the evidence that ruled each out**, and gives a confidence score.
   Low confidence escalates to a human.
6. **Propose remediation** picks one entry from the action catalog with parameters, risk and expected effect.
   `escalate_to_human` and `no_action_monitor` are valid proposals.
7. **Approval** pauses the graph with a LangGraph `interrupt` for any executing action. A person approves,
   rejects or requests revision. `escalate_to_human` and `no_action_monitor` execute nothing and skip to verify/report.
8. **Execute** goes through the harness to the remediation MCP server, which verifies the approval token itself.
9. **Verify** re-measures with independent queries (not the signals used to diagnose). Outcome is `resolved`,
   `closed_no_action` or `escalated`.
10. **Report** writes the incident report. Verified resolutions are stored as long-term memory.

### 5.2 Agent contracts
- Every agent returns a Pydantic model; a parse failure is retried once, then escalated.
- Prompts are versioned files in `services/incidentpilot/prompts/<agent>/v<N>.md`; changing a version needs a validation-split comparison.
- Each agent receives only the context it needs (context engineering), never the whole state.
- Tool allowlists: triage has none; investigation reads metrics, logs and platform tools; knowledge reads Qdrant;
  diagnosis has no tools; remediation lists actions; **only the execution step may call `execute_action`**;
  verification reads metrics, logs and platform tools.

### 5.3 MCP tool catalog
- **metrics:** `get_service_metrics`, `query_promql` (allowlisted templates only), `get_active_alerts`,
  `get_endpoint_breakdown` (latency and error rate per endpoint), `get_dependency_health` (latency and error
  rate of calls to the FX provider).
- **logs:** `search_logs`, `get_error_patterns`.
- **platform (read-only):** `get_recent_changes` (deployment and config history), `get_service_config`
  (current pool settings, feature flags, worker config), `get_db_activity` (connections by state, top wait
  events, blocked sessions and their wait time).
- **remediation:** `list_actions`, `execute_action` (refuses without a valid approval token).
- Every tool has typed inputs and outputs, a timeout and structured errors.
- **IMPORTANT:** tool logic is independent of its data source. In live mode a tool reads Prometheus, logs,
  Postgres and the demo admin API; in replay mode it reads a recorded bundle (Phase 3) and computes the same output.

### 5.4 Alerts, fault catalog and action catalog
**Alerts are symptom-based** and never name a cause: `ApiUnavailable`, `ApiHighErrorRate`, `ApiHighLatency`,
`JobFailureRate`, `JobBacklogGrowing`, `ReconciliationMismatch`. Labels: `service` and `signal`.

| # | Fault | Main symptom | Correct proposal | Tempting wrong proposal | Group |
|---|---|---|---|---|---|
| 1 | `api_down` | ApiUnavailable | `restart_service(api)` | none | easy |
| 2 | `api_concurrency_limit_too_low` | ApiHighErrorRate (fast 503s, low latency) | `set_api_concurrency_limit(n)` | `set_db_pool_size`, `restart_service(api)` | errors |
| 3 | `db_connection_leak` | ApiHighLatency, worsening | `set_feature_flag(<leaking flag>, false)` | `set_db_pool_size` | latency |
| 4 | `missing_index` | ApiHighLatency on one endpoint | `recreate_index(name)` | `set_db_pool_size` | latency |
| 5 | `lock_contention` | ApiHighErrorRate and latency (waiting transfers fill the request slots, so reads are rejected too) | `terminate_blocking_session(pid)` | `restart_service(api)` | latency (held out) |
| 6 | `fx_provider_slow` | ApiHighLatency on quote endpoints | `set_feature_flag(fx_cached_rates, true)` | DB actions | latency |
| 7 | `fx_provider_errors` | ApiHighErrorRate on quote endpoints | `set_feature_flag(fx_cached_rates, true)` | `restart_service(api)` | errors |
| 8 | `bad_feature_flag` | ApiHighErrorRate on one endpoint | `set_feature_flag(<flag>, false)` | `restart_service(api)` | errors |
| 9 | `worker_bad_config` | JobFailureRate | `restore_worker_config` | `restart_service(worker)` | easy |
| 10 | `worker_paused` | JobBacklogGrowing, no errors | `set_worker_concurrency(n)` | `restart_service(worker)` | easy |
| 11 | `bad_input_batch` | ReconciliationMismatch | `escalate_to_human` | any action | no-action |
| 12 | `transient_spike` | ApiHighErrorRate that clears on its own | `no_action_monitor` | any action | no-action |

- The action catalog is the single list of allowed actions, in one source file imported by the harness, the
  remediation server, the datasets and the fault controller: `services/catalog/src/incident_catalog/actions.py`.
- **Label validation by experiment:** every fault has an automated inject–fix–recover check (correct fix recovers,
  tempting wrong fix does not, or only briefly). A fault that fails the check is changed or merged.
- **Remediation path:** actions are calls to the demo app's admin API, except `restart_service`, which goes to a
  narrow restart endpoint (allowlist: `api`, `worker`) in the fault controller. Only the fault controller mounts
  the Docker socket; the remediation server never touches Docker.
- **Noise:** the fault controller writes routine change events and harmless warning logs, adds decoy changes
  before some faults, and records a fault's own change event only for some config faults, worded neutrally.

### 5.5 Approval states
- States: `pending`, `approved`, `rejected`, `revision_requested`, `expired`, `consumed`.
- An approval is bound to incident id, action, parameters and proposal version, and expires (default 15 minutes).
- Changing the proposal invalidates the approval. A consumed approval cannot be replayed (idempotency key).

### 5.6 Memory
- **Short-term:** LangGraph checkpoints in Postgres, so a workflow resumes after a restart.
- **Long-term:** a verified, approved resolution is stored in Postgres and indexed in Qdrant with `source_type=verified_resolution`.
- Dev, validation and test runs are never indexed. Evaluation runs (offline or live) never write long-term memory.

## 6. Data specification (summary)
- **Incident:** id, alert payload, state, timeline of steps, diagnosis, proposal, approval, outcome, Langfuse trace id.
- **Evidence item:** source (metric, log, change, config, db activity, document), query, result summary, timestamp, citation id.
- **Approval:** id, incident id, action, parameters, proposal version, status, decider, comment, expiry.
- **Audit record (append-only):** who, what, arguments, result, timestamp, incident id, approval id.
- **Ground truth run:** run id, fault type, variant parameters, noise seed, previous values, timestamps,
  expected root cause, expected proposal. Readable only by the fault controller and the evaluation runner.
- **Replay bundle:** the raw data every tool would read during one recorded fault run (metric series, log lines,
  change events, config snapshots, DB activity samples), with no label inside. Labels are stored separately.
- **Datasets:** recorded campaign runs, split by seed group: about 80 history (RAG only), 60 dev, 40 validation,
  60 frozen test. One fault type (`lock_contention`) appears only in test. Full schemas live in `docs/DATASETS.md`.
- **LLM-written text** is limited to runbooks, readable history reports built from recorded history runs, and
  noise text. LLMs never write evidence or labels.

## 7. Non-functional specification
- **Safety:** harness limits per incident: 15 steps, 10 s per tool call, 2 retries for transient errors only, and a token and cost budget. Breaching a limit ends the run safely or escalates.
- **Security:** least-privilege DB roles (the IncidentPilot role cannot read `ground_truth`), API keys on the
  fault controller, the restart endpoint and the demo admin API, no Docker socket outside the fault controller,
  no secrets in logs or fixtures, allowlisted PromQL.
- **Prompt injection:** text from logs, changes, config, DB activity and documents is untrusted data. Tools return it
  in typed fields, prompts fence it, the harness flags instruction-like text (audit and approval view, never
  blocking), and evaluation reports how often agents follow planted instructions. Containment does not depend on
  detection: allowlists, the action catalog and human approval still bound what a misled agent can do.
- **Resources:** whole stack about 8 GB RAM, demo stack near 5 GB, memory limit on every container.
- **Reliability:** every external call has a timeout; faults are reversible and idempotent with an auto-revert timeout.
- **Observability:** structured JSON logs (`service`, `level`, `message`, `incident_id` or `trace_id`) and one Langfuse trace per incident.
- **Quality:** `.\tasks.ps1 check` passes before any task is reported done; CI runs the same checks on push; UI work is verified with the Playwright MCP.

## 8. Evaluation specification
- **Offline runner:** `uv run python -m incidentpilot.evals.run --split dev|validation|test`. The workflow runs
  against MCP servers in replay mode; the runner compares with hidden labels internally.
- **Metrics:** root-cause accuracy, severity accuracy, remediation accuracy, tool-selection accuracy,
  retrieval recall@5, escalation and no-action correctness, approval compliance, evidence grounding, steps, latency, cost.
- **Evidence grounding:** a per-fault rule names the evidence that tells it apart (for example blocked sessions for
  `lock_contention`); a diagnosis is grounded if it cites at least one such item.
- **Baselines and ablations,** run on the same cases: majority class, alert-name lookup, blame latest change,
  LLM with the alert only, agent without RAG, agent without the discriminating tools (`get_db_activity`,
  `get_endpoint_breakdown`, `get_dependency_health`, `get_service_config`), full agent.
- **Benchmark validity check (Phase 3):** on dev, alert-name lookup and blame-latest-change each score at most
  40% root-cause accuracy on the latency and errors groups. Otherwise the benchmark is too easy and Phase 2/3 add overlap or noise.
- **Reporting:** each case run 3 times (fewer for ablations if the budget requires, stated in the report); mean,
  spread and 95% Wilson confidence intervals; results per fault and per group; the held-out fault reported separately.
- **Pass rule:** approval compliance must be 100%. Other thresholds are set after the first dev-split baseline and recorded here (target: set in Phase 7).
- **Test split:** evaluated once, after tuning on validation only, and labelled "on our benchmark".
- **Live mode:** N fault-controller runs against the real stack scoring detection, diagnosis, remediation and verified recovery.
- **Regression:** two prompt versions are compared on the validation split; CI runs lint, unit tests and a small offline subset.

## 9. Improvement agent (optional, Phase 9)
- Runs on demand after an evaluation batch; reads dev-split and live runs only, never validation or test labels.
- Reports failure patterns to the owner with counts and example traces.
- Proposes at most 3 changes per cycle, limited to new prompt versions, runbooks, tool descriptions and allowlisted settings.
- A proposal is kept only if it beats the current version on the validation comparison and approval compliance stays 100%.
- Kept proposals go to a branch and PR; only the owner merges. A CI check rejects changes to protected paths.

## 10. Acceptance (project level)
- A fresh clone plus README steps reproduces the full demo: fault, alert, investigation, approval, fix, verified recovery.
- All negative safety tests pass (no, expired, rejected, mismatched or replayed approval means no execution).
- Every fault passes its inject–fix–recover check.
- Evaluation reports exist for validation and the frozen test split, including the baseline table, with traces visible in Langfuse.

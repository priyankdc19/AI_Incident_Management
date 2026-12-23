# Datasets: recorded fault runs for evaluation

How IncidentPilot's evaluation data is made: what one recorded run (a **replay bundle**) contains, where its
answer (the **label**) lives, how runs are split, how many there are, what makes a run good enough to keep, and
what LLMs may and may not write. Decisions 15, 16, 17, 20, 33 and 34 give the reasons.

**IMPORTANT:** runtime agents never read labels, the campaign plan or anything under `datasets/output/labels/`
(AGENTS.md). In replay mode the MCP servers get one bundle directory and nothing else.

## 1. Where things live

```
services/catalog/src/incident_catalog/
  actions.py              the action catalog (single source; section 7)
  queries.py              the recorded PromQL query set (task 3.2; section 3.2)
datasets/                 package: campaign runner, bundle writer, splitter, validators, baselines, reports
  manifests/              committed: splits.json, test_sha256.txt, release_sha256.txt
  reports/                committed: quality_report.md
  output/                 git-ignored; published as release assets (section 9)
    bundles/<bundle_id>/  one directory per accepted run (section 3)
    labels/labels.jsonl   one label per accepted run (section 4)
    labels/plan.jsonl     the campaign plan (section 5.2)
    campaign.jsonl        every attempt, accepted or discarded, with its reason
    history_reports/      LLM-written postmortems of history runs (section 8)
```

`bundle_id` is a random UUID made by the campaign runner. It is not the fault controller's run id, so nothing in
a bundle points into the ground-truth table.

## 2. One recorded run

The campaign runner, for each row of the plan:

1. waits until the stack is healthy (no alert pending or firing, no fault active; at most 10 minutes);
2. restarts the noise generator with the row's noise seed, then waits for a **quiet period**: the stack stays
   healthy for 5 minutes, so the minutes before the alert show only this run and noise (decision 36);
3. injects the row's fault with the row's seed (the controller draws the variant, its own change event and the
   decoy from that seed);
4. waits for the first Alertmanager webhook (at most 10 minutes). If it is not one of the fault's expected alerts
   (the sets in `docs/FAULTS.md`), the run is discarded;
5. sets **`observed_at` = webhook received + 60 s**, the moment IncidentPilot's investigation would read its tools,
   and records the bundle as of `observed_at`;
6. reverts the fault and waits until every alert clears (at most 7 minutes);
7. checks the quality rules (section 6) and marks the attempt accepted or discarded.

The variable load (`scripts/load.py --mode variable --rate 100`) runs for the whole campaign, not per run.
Alertmanager's webhook goes to the campaign runner, which listens where IncidentPilot will (`ALERT_WEBHOOK_URL`,
port 8000), so `alert.json` is exactly what IncidentPilot would receive.

Runs follow each other, so the older part of a 30-minute window can show an earlier, resolved incident, as a
busy real system would. The quiet period keeps at least the last 5 minutes before inject (about 7–8 minutes
before `observed_at`) free of other runs.

## 3. Bundle schema (version 1)

A bundle holds the raw data every MCP tool would read at `observed_at`, and nothing after it. In replay mode each
tool's data source reads the bundle and treats `observed_at` as "now", so a replayed tool returns what the live
tool would have returned (decision 15). A bundle contains no label, seed, fault name or controller run id.

| File | Content | Window |
|---|---|---|
| `bundle.json` | `schema_version`, `bundle_id`, `observed_at`, the window of each source, row counts, recorder git commit (suffixed `-dirty` when the working tree had uncommitted changes) | - |
| `alert.json` | the Alertmanager webhook payload that opened the incident, as received | - |
| `alerts_state.json` | every alert Prometheus reports (pending or firing) at `observed_at` | instant |
| `metrics.json` | the result of every query in the recorded query set (section 3.2) | 30 min, 15 s step |
| `logs.jsonl.gz` | every log line of `demo-api` and `demo-worker` from Loki, oldest first, gzip-compressed (the FX provider is external, so it has no logs here) | 30 min, all lines |
| `changes.json` | rows of `change_events` (deployments, config and flag changes, maintenance) | 2 h |
| `config.json` | `GET /admin/config`: pool size, concurrency limit, feature flags, worker config and version; when the API is down, the error a live tool would get | instant |
| `db_activity.jsonl` | one sample every 10 s (section 3.3) | 10 min |
| `db_schema.json` | indexes per demo table, from `pg_indexes` | instant |

All timestamps are UTC ISO 8601. Windows end at `observed_at`. Expected size: under 3 MB per bundle, about 700 MB
for the full campaign.

### 3.1 Why these windows

- 30 minutes of metrics and logs covers the fault's start (alerts fire 40–110 s after it), the decoy (1–5 minutes
  before it) and a healthy baseline to compare against.
- 2 hours of change events is the longest look-back `get_recent_changes` allows. It includes routine noise and
  changes left by earlier runs, as a real change log would.
- 10 minutes of database samples shows how sessions developed; Postgres keeps no history, so these are sampled
  during the run.

### 3.2 The recorded query set

Prometheus evaluates each named query over the window at recording time, and the bundle stores the result. The
same named queries are the metrics server's PromQL allowlist in Phase 4, so live and replay run the same
expressions. Tools filter the stored result by label (for example one endpoint) and slice it by time. Adding a
query after the full campaign means recording again, so the set is frozen after the pilot (task 3.2) and before
the full campaign (task 3.4).

| Query id | What it measures |
|---|---|
| `api_up`, `worker_up` | scrape target up (1) or down (0) |
| `api_request_rate` | requests per second by endpoint and status |
| `api_error_ratio` | share of requests answered with 5xx |
| `api_latency_p50`, `api_latency_p95` | latency quantiles by endpoint |
| `api_latency_p95_overall` | 95th percentile over all endpoints (what the latency alert uses) |
| `api_in_flight`, `api_in_flight_limit` | requests being served, and the limit |
| `db_pool_in_use`, `db_pool_size` | request-pool connections checked out, and the pool size |
| `dependency_request_rate` | FX provider calls per second by outcome |
| `dependency_latency_p95` | FX provider call latency |
| `process_cpu` | CPU seconds per second of the API and the worker processes |
| `job_queue_depth` | jobs waiting |
| `jobs_processed_rate`, `jobs_failed_rate` | jobs completed and failed per second by job type |
| `reconciliation_mismatches` | mismatches found in the last 5 minutes |
| `alerts` | the `ALERTS` series: which alerts were pending or firing over time |

Rates use a 1-minute range, like the alert rules. The exact PromQL lives in `incident_catalog/queries.py`.

### 3.3 Database activity samples

Each sample covers sessions on the `demo_app` database only, so the ground-truth database and its roles never
appear. The recorder's own session is left out.

- **Sessions:** `pid`, user, `application_name`, state, wait event type and name, transaction age, query age,
  the first 200 characters of the query, and the pids blocking it (`pg_blocking_pids`).
- **Table counters** for each demo table: sequential scans, index scans and live rows.

## 4. Label schema (version 1)

One JSON object per line in `labels/labels.jsonl`, written by the campaign runner from the fault controller's run
record. An LLM never writes or edits a label.

| Field | Meaning |
|---|---|
| `schema_version`, `bundle_id`, `controller_run_id` | identity; the controller run id is only here |
| `plan_row`, `split` | the plan row (the seed group) and its split |
| `fault_type`, `group` | fault and its SPEC group: `easy`, `errors`, `latency`, `no_action` |
| `held_out` | true only for `lock_contention` |
| `variant` | the parameters the controller drew, for example `{"limit": 3}` |
| `seed`, `noise_seed` | the seeds used |
| `own_change_event`, `decoy` | whether the run had its own neutral change event and a decoy (controller `context`) |
| `root_cause_code` | the cause category (section 4.1); root-cause accuracy compares this |
| `expected_root_cause` | the controller's one-sentence cause, for reports and humans |
| `expected_proposal` | the catalog action and parameters; remediation accuracy uses `incident_catalog.matches` |
| `alert`, `fired_after_s`, `recovered_after_s` | which alert opened the incident and the timings |
| `injected_at`, `observed_at` | UTC timestamps |

### 4.1 Root-cause codes

A closed list the diagnosis agent chooses from, plus `unknown`. Codes name a category of cause, not a fault run,
and are written in plain operational words.

| Code | Fault | Code | Fault |
|---|---|---|---|
| `service_down` | `api_down` | `dependency_errors` | `fx_provider_errors` |
| `concurrency_limit_too_low` | `api_concurrency_limit_too_low` | `faulty_feature_flag` | `bad_feature_flag` |
| `connection_leak` | `db_connection_leak` | `worker_config_invalid` | `worker_bad_config` |
| `missing_index` | `missing_index` | `worker_stopped` | `worker_paused` |
| `blocking_session` | `lock_contention` | `bad_input_data` | `bad_input_batch` |
| `dependency_slow` | `fx_provider_slow` | `transient_load` | `transient_spike` |

## 5. Splits and sizes

### 5.1 Sizes

| Split | Use | Runs per regular fault | `lock_contention` | Total |
|---|---|---|---|---|
| history | RAG history reports only; never scored | 7 | 0 | 77 |
| dev | building and debugging; baselines; validity check | 5 | 0 | 55 |
| validation | prompt and design comparisons (tuning) | 4 | 0 | 44 |
| test | evaluated once, after tuning, then frozen | 4 | 14 | 58 |
| **all** | | **20** (× 11 faults) | **14** | **234** |

Per-fault counts are equal so results per fault are comparable. Test holds more `lock_contention` runs so the
held-out fault, reported on its own, has a usable confidence interval. The 24-run **pilot** (2 per fault, task 3.2)
is not part of any split: it tests the recorder and validators, and its bundles are kept apart under
`output/pilot/`.

### 5.2 The campaign plan and seed groups

Before recording, a seeded plan lists 234 rows: fault, seed, noise seed and split. Each row is a **seed group**.
If an attempt is discarded, the row is tried again with the same seeds (at most 3 attempts), and only one accepted
bundle per row is kept, so retries can never put the same seeds in two splits. Row order is shuffled, so faults
and splits are spread evenly over the nights and the time of day says nothing about the answer.

Rules the splitter and validators enforce:

- every bundle belongs to exactly one split, and no `bundle_id`, seed or noise seed appears in two splits;
- `lock_contention` appears only in test, so RAG has no report about it;
- history reports are made only from history bundles;
- the test split is frozen with a SHA-256 manifest (`manifests/test_sha256.txt`) and evaluated once (AGENTS.md).

`manifests/splits.json` (bundle id to split) is committed. It holds no fault names.

## 6. Quality criteria

### 6.1 Per run: accept or discard

| Discard reason | Rule |
|---|---|
| `stack_unhealthy` | the stack was not healthy within 10 minutes, or found no 5-minute quiet period within 10 more |
| `no_alert` | no webhook within 10 minutes of inject |
| `unexpected_alert` | the first webhook was not one of the fault's expected alerts |
| `data_gap` | Prometheus has a gap of more than 15 s inside the window, or the load generator logged a pause (laptop standby) |
| `incomplete_bundle` | a source is empty that cannot be empty (no metrics, or fewer than 50 database samples) |
| `not_recovered` | alerts did not clear within 7 minutes of revert |
| `recorder_error` | the recorder failed; the error is logged |

Every attempt goes to `campaign.jsonl` with its reason.

### 6.2 Per dataset

- Discard rate is reported per fault. **If more than 15% of attempts are discarded, the cause is fixed before
  recording more** (phase risk list).
- Bundle and label schemas validate; every `expected_proposal` is a valid catalog proposal.
- **Leakage test:** no bundle contains a fault type name or cause word (the whole-word banned list of
  `test_fault_controller_leak_words.py`, which covers `fault`, `inject`, `chaos` and every fault name), any
  `expected_root_cause` text, a controller run id, a seed, or `ground_truth`.
- Noise is present: the quality report shows change events per bundle and the actual shares of decoys (target 30%)
  and own change events for config faults (target 60%).
- **Benchmark validity check (dev):** alert-name lookup and blame-latest-change each score at most 40%
  root-cause accuracy on the `latency` and `errors` groups (SPEC 8). Otherwise the benchmark is too easy and
  Phase 2 adds overlap or noise.
- `reports/quality_report.md` holds all of the above, plus counts per fault and split.

### 6.2.1 Running the checks

- `uv run python -m incident_datasets.quality pilot|full` runs every validator (schemas, splits, held-out
  fault, catalog, leakage, history reports), the noise counts and the baselines, writes the quality report
  (`output/pilot/quality_report.md` for the pilot, the committed `reports/quality_report.md` for the full
  recording) and exits 1 if a validator fails.
- `uv run python -m incident_datasets.freeze` writes `manifests/splits.json` and `manifests/test_sha256.txt`
  (a SHA-256 for every file of every test bundle and for each test label); `--verify` checks them.

### 6.2.2 Baselines

Three non-LLM baselines predict a root-cause code from the bundle alone (`incident_datasets.baselines`):

| Baseline | Reads | Predicts |
|---|---|---|
| majority class | nothing | the most common cause in the fitting cases |
| alert-name lookup | the firing alert's name | the cause most often behind that alert |
| blame latest change | the latest change event (kind and text) | the cause most often behind that change |

They are **fitted on history and scored on dev** (decision 39): history is what IncidentPilot's RAG knows,
and dev cases are unseen. Unseen keys fall back to the majority class; ties go to the alphabetically first
code. The pilot has no history split, so it is scored leave-one-out and is informative only.

### 6.3 Owner review (pilot)

The owner opens a few pilot bundles and checks they look like the live system:

- the graphs match what Prometheus showed at the time;
- the log lines and change events read like a real service;
- nothing names a fault or its cause.

## 7. Action catalog

`services/catalog/src/incident_catalog/actions.py` is the single list of actions. The harness, the remediation
MCP server, the datasets and the fault controller import it (decision 33).

- **Action codes:** `restart_service`, `set_db_pool_size`, `set_api_concurrency_limit`, `set_feature_flag`,
  `restore_worker_config`, `set_worker_concurrency`, `recreate_index`, `terminate_blocking_session`,
  `escalate_to_human`, `no_action_monitor`.
- **Each action defines** its parameters with bounds, its kind (`change`, `escalate`, `monitor`), and where it is
  executed (demo admin API, the fault controller's restart endpoint, or nowhere).
- **Bounds may be stricter than the admin API's.** For example, remediation never sets worker concurrency to 0.
- **A proposal counts as correct** (`matches`) if the action is the same and every parameter equals the label,
  except parameters with a minimum: a concurrency limit of at least 16, or a worker concurrency of at least 1.

## 8. LLM usage rules

- **LLMs never write evidence or labels.** Bundles come from real runs; labels come from the fault controller.
- **History reports** are the only LLM-written dataset text:
  - **Input:** a history bundle and its label.
  - **Output:** a short postmortem with summary, timeline, evidence, root cause, fix and prevention, plus metadata
    for Qdrant (`source_type=history_report`, fault group, root-cause code, alert).
  - **Wrong first hypothesis:** about a quarter of reports describe a wrong first hypothesis that was corrected,
    as real postmortems do.
  - **No invented data:** every number and quote in a report must come from the bundle. A check compares them
    and rejects a report that invents data.
- **Generator model** (decision 17):
  - It must be an OpenRouter model from a different family than the agent's model.
  - The model id and the prompt version are pinned and stored with every report.
  - A 10-report pilot with its measured cost runs before the bulk generation, and the owner reviews it.
  - Pinned: `mistralai/mistral-5-flash-20261217`, reasoning effort medium, prompt `history-report-v2`
    (decision 40). The generator is
    `uv run python -m incident_datasets.history_reports pilot|all`; it writes `output/history_reports/<bundle_id>.json`
    and a readable `<kind>_review.md`.
- **Never for evaluation splits:** dev, validation and test bundles never go to a generator model, and no report is
  made from them.
- **Stored outputs:** generated reports are kept and published with the bundles, so evaluation never calls a
  generator again.

## 9. Publishing and reproducibility

- **What is published:** bundles, labels, the plan, history reports and `campaign.jsonl` go to a GitHub release
  as separate zip files, each with a SHA-256 checksum. The repository keeps only manifests and reports.
  `uv run python -m incident_datasets.package` builds them reproducibly in `output/release/` (sorted entries,
  fixed timestamps) and writes `manifests/release_sha256.txt`; `--verify` checks downloaded zips against it.
- **Reproducing an evaluation:** a fresh clone downloads the release assets and checks the checksums, then the
  evaluation runner can reproduce an evaluation without re-recording.
- **Public labels:** the labels are public as well. They are kept in their own zip, which runtime services never
  read. Anyone training on public data could see them, so the test results are reported as "on our benchmark".
- **Schema changes:** any change to the bundle schema or the recorded query set bumps `schema_version` and needs
  a new recording.

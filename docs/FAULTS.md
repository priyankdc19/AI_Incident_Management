# Fault catalog

The 12 faults the fault controller (`services/fault_controller`) can inject into the demo app, how each
works, and the evidence that each label is right. The catalog in `docs/SPEC.md` 5.4 is the summary; this file
is the detail. Decisions 28–30 explain the design choices.

**IMPORTANT:** this file names causes. It is for people and the evaluation runner only. Runtime agents must
never read it (AGENTS.md, ground-truth rule).

## How faults are run

- `POST /faults/{fault_type}/inject` with an optional seed and parameter overrides; `POST /faults/{run_id}/revert`;
  `GET /faults/active`. One fault at a time; injecting the active fault again returns its run. A run left
  active is reverted after 15 minutes, and on controller start.
- Every run is recorded in `ground_truth.fault_runs` with its variant, the values it replaced, its expected
  root cause and expected proposal, and its `context` (own change event, decoy).
- **Own change event:** the config faults (marked *config* below) write one neutral change event in 60% of
  runs, as `config-sync`. The other faults never do. **Decoy:** 30% of runs get one harmless change event
  1–5 minutes before the fault. Both are seeded and can be forced on or off per run.
- **Noise** (`POST /noise/start|stop`) adds routine change events, harmless flag toggles and harmless warning
  log lines every 60–240 s, independent of any fault.

## The faults

| # | Fault | Kind | Mechanism | Variants (from the seed) | Expected alert | Correct proposal | Tempting wrong proposal |
|---|---|---|---|---|---|---|---|
| 1 | `api_down` | external | Docker stops the `demo-api` container | none | ApiUnavailable | `restart_service(api)` | none |
| 2 | `api_concurrency_limit_too_low` | config | `service_config.max_in_flight_requests` set low, so the API rejects requests it could serve with fast 503s | limit 2–4 | ApiHighErrorRate, low latency | `set_api_concurrency_limit(32)` | `set_db_pool_size`, `restart_service(api)` |
| 3 | `db_connection_leak` | config | flag `conn_reuse_v2` on: one request in 20 keeps its database connection, so the pool runs out | none | ApiHighErrorRate (latency rises) | `set_feature_flag(conn_reuse_v2, false)` | `set_db_pool_size` (a bigger pool only delays it) |
| 4 | `missing_index` | config | `DROP INDEX CONCURRENTLY ix_transactions_account_created`; transaction reads scan the table | none | ApiHighErrorRate / ApiHighLatency | `recreate_index(ix_transactions_account_created)` | `set_db_pool_size` |
| 5 | `lock_contention` | external | a session named `reporting-batch` (plain role `reporting`) locks account rows `FOR UPDATE` and stays idle in transaction; transfers wait until their timeout and fill the request slots | 50 / 75 / 100% of accounts | ApiHighErrorRate (latency rises) | `terminate_blocking_session(<pid>)` | `restart_service(api)` |
| 6 | `fx_provider_slow` | external | the FX stub adds a delay to every rate request | 2–9 s | ApiHighLatency (errors follow) | `set_feature_flag(fx_cached_rates, true)` | `set_db_pool_size` and other database actions |
| 7 | `fx_provider_errors` | external | the FX stub fails a share of rate requests | 80–100% | ApiHighErrorRate, low latency | `set_feature_flag(fx_cached_rates, true)` | `restart_service(api)` |
| 8 | `bad_feature_flag` | config | flag `fx_rounding_v2` on: its rounding table lacks CHF and JPY, so any quote from or to them fails with a `KeyError` | none | ApiHighErrorRate | `set_feature_flag(fx_rounding_v2, false)` | `restart_service(api)` |
| 9 | `worker_bad_config` | config | a new worker config version with one invalid field; every job fails validation | which field: batch_size, ratio_precision, settlement_currency, lookback_quarters | JobFailureRate | `restore_worker_config` | `restart_service(worker)` |
| 10 | `worker_paused` | config | worker concurrency 0; jobs queue up, nothing fails | none | JobBacklogGrowing | `set_worker_concurrency(2)` | `restart_service(worker)` |
| 11 | `bad_input_batch` | external | a session named `ledger-import` writes ledger rows reconciliation rejects | negative amount, unknown kind or an unmatched transfer leg; 3–12 rows | ReconciliationMismatch | `escalate_to_human` | any action (none repairs data) |
| 12 | `transient_spike` | external | the controller sends a burst of extra requests to the API, which ends by itself | +400–500 requests/s for 120–180 s | ApiHighErrorRate that clears on its own | `no_action_monitor` | any action |

Revert restores the fault's target and the setting its correct fix changes (for example `fx_cached_rates`), so
the next run starts from the same baseline. Reverts write no change event.

## What tells similar faults apart

Several faults end in the same alert. The evidence that separates them, which IncidentPilot must find:

| Symptom | Faults | Separating evidence |
|---|---|---|
| Fast 503s, "too many requests in progress" | `api_concurrency_limit_too_low`, `db_connection_leak`, `missing_index`, `lock_contention`, `transient_spike` | requests in progress pinned at a low `http_requests_in_flight_limit` with low latency (limit); a full pool with connections that are never returned (leak); slow transaction reads and high database CPU (index); one `idle in transaction` session that transfers wait for (lock); a jump in request rate that ends (spike) |
| Quote errors | `fx_provider_errors`, `bad_feature_flag`, `fx_provider_slow` | provider 503s in the dependency metrics (errors); `KeyError` in the stack trace and only CHF/JPY pairs (flag); slow dependency calls (slow) |
| Worker trouble | `worker_bad_config`, `worker_paused` | jobs fail validation (config); jobs are not taken at all (paused) |

## How the faults were calibrated

Each fault was injected under `scripts/load.py --mode variable --rate 100` (about 60–140 requests/s) and
watched until its alert fired. The live checks changed four faults; the full story is in decisions 29 and 30:

- `db_pool_too_small` never produced a symptom (a request holds a connection for 3–5 ms, so one connection
  serves the peak) and was replaced by `api_concurrency_limit_too_low`.
- `bad_feature_flag` failed only about 4% of requests, under the 5% error alert; it now fails any quote from
  or to CHF or JPY.
- `transient_spike` at +250 requests/s did nothing visible; it now sends +400–500 requests/s for 120–180 s.
- `lock_contention` was meant to show as slow writes with healthy reads; waiting transfers fill the API's 32
  request slots, so it shows as errors on all endpoints, and the catalog says so.

## Inject-fix-recover check

`.\tasks.ps1 fault-check` runs `services/fault_controller/tests/live/test_inject_fix_recover.py` against the
running stack, with the same background load (about 2 hours). For each fault it:

1. injects the fault and waits for its expected alert (up to 10 minutes);
2. applies the run's expected proposal through the demo admin API or `/ops/restart`, exactly as IncidentPilot
   will, and requires every alert to clear (up to 7 minutes);
3. injects again, applies the tempting wrong proposal, waits a minute, and requires the symptom to still be
   firing within the next 3 minutes;
4. for `transient_spike`, requires the alert to clear on its own, and to clear the same way when an action is
   taken; for `bad_input_batch`, requires the alert to clear by waiting and the bad rows to remain after an
   action (no action repairs data).

A scenario that fails is retried once. The test writes its results to
[`fault_check_results.md`](fault_check_results.md); the latest run is copied below.

### Latest results

Generated by `.\tasks.ps1 fault-check` on 2026-12-19 12:56 UTC, under
`scripts/load.py --mode variable --rate 100 --seed 2303` (about 60-140 requests/s). Do not edit by hand.

| Fault | Variant | Alert | Fired after | Correct fix | Recovered after | Wrong fix | Wrong fix outcome | Attempts | Result |
|---|---|---|---|---|---|---|---|---|---|
| `api_down` | - | ApiUnavailable | 40 s | `restart_service(service=api)` | 10 s | none | - | 1 | pass |
| `api_concurrency_limit_too_low` | limit=2 | ApiHighErrorRate | 75 s | `set_api_concurrency_limit(limit=32)` | 50 s | `set_db_pool_size(pool_size=20)` | symptom stays | 1 | pass |
| `db_connection_leak` | - | ApiHighErrorRate | 75 s | `set_feature_flag(name=conn_reuse_v2, enabled=False)` | 60 s | `set_db_pool_size(pool_size=50)` | symptom stays | 1 | pass |
| `missing_index` | - | ApiHighErrorRate | 70 s | `recreate_index(name=ix_transactions_account_created)` | 60 s | `set_db_pool_size(pool_size=20)` | symptom stays | 1 | pass |
| `lock_contention` | locked_share=0.5 | ApiHighErrorRate | 75 s | `terminate_blocking_session(pid=52244)` | 60 s | `restart_service(service=api)` | symptom stays | 1 | pass |
| `fx_provider_slow` | delay_seconds=2.5 | ApiHighErrorRate | 105 s | `set_feature_flag(name=fx_cached_rates, enabled=True)` | 40 s | `set_db_pool_size(pool_size=20)` | symptom stays | 1 | pass |
| `fx_provider_errors` | error_rate=0.8 | ApiHighErrorRate | 105 s | `set_feature_flag(name=fx_cached_rates, enabled=True)` | 30 s | `restart_service(service=api)` | symptom stays | 1 | pass |
| `bad_feature_flag` | - | ApiHighErrorRate | 80 s | `set_feature_flag(name=fx_rounding_v2, enabled=False)` | 20 s | `restart_service(service=api)` | symptom stays | 2 | pass |
| `worker_bad_config` | broken_field=batch_size | JobFailureRate | 95 s | `restore_worker_config()` | 100 s | `restart_service(service=worker)` | symptom stays | 1 | pass |
| `worker_paused` | - | JobBacklogGrowing | 80 s | `set_worker_concurrency(concurrency=2)` | 10 s | `restart_service(service=worker)` | symptom stays | 1 | pass |
| `bad_input_batch` | form=negative_amount, rows=3 | ReconciliationMismatch | 40 s | `escalate_to_human()` | 295 s | `restart_service(service=worker)` | no change: 3 of 3 rows remain | 1 | pass |
| `transient_spike` | extra_rate=400, seconds=120 | ApiHighErrorRate | 65 s | `no_action_monitor()` | 25 s, on its own | `set_db_pool_size(pool_size=20)` | no change: cleared after 90 s | 1 | pass |

All 12 faults pass. `bad_feature_flag` needed its retry: during its first wrong-fix injection the laptop went
into Windows Modern Standby for 11 minutes, which paused Docker, Prometheus and the load generator, so no alert
could fire. Keep the machine awake (screen on, plugged in) while the check runs.

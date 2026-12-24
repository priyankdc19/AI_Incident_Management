---
doc_id: runbook-api-high-latency
alert: ApiHighLatency
service: demo-api
category: latency
severity: high
generated_by: mistralai/mistral-5-flash-20261217
reviewed_by: anthropic/claude-sonnet-5.6
prompt_version: runbook-v1
---

# Diagnose demo-api high latency

1. **Establish scope and trajectory.** Run `get_service_metrics` with `service=demo-api`, then `get_endpoint_breakdown`. Compare current latency with its recent minimum, maximum, and longer median using `query_promql` with `api_latency_p95_overall` and `api_latency_p95`. One slow endpoint points toward that endpoint’s dependency, database work, or service path; broad latency points toward shared database, capacity, or traffic effects. Also run `get_active_alerts` for correlated worker or reconciliation signals. Continue to step 2 for dependency evidence and step 3 for shared-resource evidence.

2. **Test the external FX path.** Run `get_dependency_health`. Elevated provider latency, timeouts, errors, or failure share alongside slow FX-related endpoints supports provider involvement. Normal provider health while API latency remains high rules it out as the current driver; continue to step 3. Endpoint-specific latency without corresponding provider symptoms instead directs attention to the API or database.

3. **Inspect Postgres and pool behaviour.** Use `query_promql` with `db_pool_in_use` and `db_pool_size`, plus `get_db_activity`. A nearly exhausted pool with database waits supports pool or database saturation. Sessions waiting on locks, identified blocking pids, or long open transactions support lock or transaction interference. Scan counters can support a database-access path problem. Healthy pool and database activity make this explanation weaker; continue to step 4. If worker alerts coincide with database contention, inspect `job_queue_depth`, `jobs_processed_rate`, and `jobs_failed_rate` before attributing the cause solely to the API.

4. **Inspect API capacity and demand.** Use `query_promql` with `api_in_flight`, `api_in_flight_limit`, `api_request_rate`, `api_error_ratio`, and `process_cpu`. In-flight requests at the limit with immediate 503 responses support overload or rejection; rising request rate or CPU can explain pressure without proving which resource is exhausted. Below-limit in-flight requests with high latency direct attention back to dependencies or Postgres.

5. **Correlate changes without treating them as proof.** Run `get_recent_changes` over the available recent window and `get_service_config`. Compare deployments, scaling, maintenance, runtime settings, feature flags, fallback behaviour, and worker configuration with the latency onset. Confirm a lead only when timing and a matching mechanism agree, such as new database waits after a relevant change. Rule it out when latency predates it, the suspected mechanism is absent, or unaffected paths show the same timing.

6. **Find supporting or conflicting errors.** Run `get_error_patterns` with `service=demo-api`; use new patterns and their preceding counts to select an exact substring for `search_logs`. Look for timeout, pool, lock, rejection, or fallback messages consistent with the metrics. Conflicting evidence goes to step 8.

7. **Check correctness before remediation.** Inspect `reconciliation_mismatches` through `query_promql` and review active alerts. Any indication that ledger correctness is at stake requires `escalate_to_human`, not a performance tuning action.

8. **Choose one outcome.** Propose `no_action_monitor` only when latency is already recovering toward or below 1 second and no evidence identifies an active cause. Use `escalate_to_human` for conflicting evidence, correctness risk, or when no catalog action fits. Otherwise run `list_actions` and propose exactly one evidence-matched action: `terminate_blocking_session` for a confirmed blocker, `set_db_pool_size` for pool saturation with database headroom, `set_api_concurrency_limit` only with downstream headroom, `set_feature_flag` for a confirmed flag/fallback mechanism, `recreate_index` for supported missing-index evidence, or a worker action for demonstrated shared-database contention. `restart_service` requires evidence of a service-local fault. Submit the chosen action through `execute_action` only with valid human approval.

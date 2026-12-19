# Phase 1 — Demo financial application (System A) (4–5 days)

**Goal:** a small, realistic "production" app that IncidentPilot can watch and that can fail in several
different ways with overlapping symptoms.
**ADLC/FDE concepts:** business context, observability foundations, production realism.
**Depends on:** Phase 0 (Postgres running, `demo_app` database exists).

## Deliverables
- `services/demo_app`: Financial Data API (FastAPI, port 8001), background worker, admin API.
- `services/demo_app` FX provider stub (FastAPI, port 8003), run as its own container.
- Postgres `demo_app` schema via Alembic, seeded deterministically.
- Prometheus metrics, JSON logs, Alertmanager with six symptom-based alert rules.
- `scripts/load.py` traffic generator with a varying, seeded traffic pattern.
- GitHub Actions CI (ruff, mypy, pytest) on every push.
- Compose services with memory limits; whole stack near 5 GB.

## Design notes
- **Story:** the API serves companies, accounts and transactions, gives FX quotes using an external rate
  provider, and accepts transfers. The worker runs settlement and reconciliation jobs.
- **Tables:** `companies`, `financial_records`, `accounts`, `transactions` (large, see below),
  `processing_jobs` (status: queued, running, done, failed; type: settlement, reconciliation),
  `worker_config_versions` (every version; the highest id is current; the worker marks versions known good),
  `feature_flags`, `service_config` (runtime overrides) and `change_events`.
- **Runtime config (decision 23):** pool size, pool timeout and worker concurrency start from env and can be
  overridden in `service_config`; flags live in `feature_flags`. Both persist, so a restart does not undo a change
  (a restart is a tempting wrong fix, not a real one). The API applies admin changes at once and polls the tables
  every few seconds for direct database changes. Admin and config work use a separate 2-connection control pool,
  so fixes still apply when the request pool is exhausted.
- **`transactions` size:** about 2 million narrow rows generated in SQL (`generate_series`), with an index on
  `(account_id, created_at)`. It must be large enough that dropping the index measurably slows
  `GET /api/accounts/{id}/transactions` under load. **Measured in 1.1** (2M rows, 233 MB, Postgres 512 MB limit kept):
  each query becomes a 29 ms parallel scan; endpoint capacity falls from about 300 to about 75 requests/s.
  At 10 concurrent clients p95 goes 106 → 182 ms; at 40, 162 → 703 ms. Recreating the index takes 1–3 s.
- **Endpoints:**
  - `GET /api/companies`, `GET /api/financials/{company_id}`
  - `GET /api/accounts/{id}/transactions` (uses the index)
  - `POST /api/transfers` (writes rows inside a transaction; lock contention target)
  - `GET /api/fx/quote?from=&to=` (calls the FX stub; honours the `fx_cached_rates` flag; built in 1.2 with the stub)
  - `POST /api/processing-jobs`, `GET /api/processing-jobs/{job_id}`, `GET /health`
- **Admin API** (`/admin/*`, header `X-Admin-Key` = `DEMO_ADMIN_API_KEY`, add to `.env.example`): read config;
  set DB pool size (rebuilds the engine); set a feature flag; restore last known good worker config; set worker
  concurrency; recreate a named index; terminate a session only if it is currently blocking others and is not a
  superuser or system session. These are exactly the catalog actions; nothing else is exposed.
- **Feature flags:** about 8 flags with neutral product names, most of them harmless. Two have real effects
  that Phase 2 faults use: one enables a connection-reuse code path that leaks connections, one enables a
  rounding change that fails quotes for some currencies. `fx_cached_rates` switches quotes to cached rates. Switching
  the connection-reuse flag off releases the connections that path holds.
- **FX stub:** returns rates; has a control endpoint (key from env) to add delay or an error rate. Only the fault controller uses that endpoint.
- **Quote endpoint (built in 1.2):** live rates from the stub (502 on provider error, 504 on timeout) and an in-memory
  cache of the last good rates; `fx_cached_rates` serves from that cache (503 if it is empty). `fx_rounding_v2` uses a
  minor-units table that lacks JPY and CHF, so quotes from or to them fail with a 500 and a `KeyError` in the logs
  (widened in 2.1 so the fault trips the error alert).
- **Worker (built in 1.2):** 8 slots, of which the first `worker_concurrency` take jobs, so concurrency changes at
  runtime. Every job validates the current worker config; a version under which a job succeeds is marked known good.
  Settlement computes ratios over `lookback_quarters`; reconciliation checks rows since the last watermark (invalid
  amounts or kinds, unbalanced transfers) under an advisory lock. The worker also enqueues a reconciliation job every
  60 s, so a paused worker builds a backlog.
- **IMPORTANT:** `change_events` (timestamp, kind, description, actor) records config and deployment changes.
  The admin API writes a row for every change it makes. Phase 4 exposes it through `get_recent_changes`.
- **Metrics (exact names, used by alerts, MCP and datasets):**
  `http_request_duration_seconds{endpoint}` (histogram), `http_requests_total{endpoint,status}`, `http_requests_in_flight` (added in 1.4),
  `db_pool_in_use`, `db_pool_size`, `dependency_request_duration_seconds{dependency}` (histogram),
  `dependency_requests_total{dependency,status}`, `jobs_processed_total{job_type}`, `jobs_failed_total{job_type}`,
  `job_queue_depth`, `reconciliation_mismatches_total`.
- **Logs:** JSON with `service`, `level`, `message`, `trace_id`. A request middleware sets `trace_id`. A low rate of
  harmless warnings is normal (for example retried calls), so logs are not empty on a healthy day.
  Built (1.3): every API request logs one line (`endpoint`, `status`, `duration_ms`); 4xx responses log at
  `warning`, so the load script's small share of invalid requests (1.4) forms the harmless baseline. The API and
  worker write files on the `app_logs` volume; Grafana Alloy ships them to Loki (decision 25). Worker metrics are on `:8004`.
- **Alerts (symptom-based only, IMPORTANT: no alert names a cause):**
  `ApiUnavailable` (`up == 0` for 30 s), `ApiHighErrorRate` (5xx ratio above 5% for 1 min),
  `ApiHighLatency` (p95 above 1 s for 1 min), `JobFailureRate` (above 20% over 2 min),
  `JobBacklogGrowing` (queue depth rising for 3 min), `ReconciliationMismatch` (mismatches increased in 5 min).
  Labels: `service` and `signal` (availability, errors, latency, backlog, data). Thresholds are starting points; tune them in 1.4.
  Built (1.4): rules in `infra/prometheus/alerts.yml`; latency and error alerts aggregate all endpoints (decision 26).
  Alertmanager on 9093 posts to `ALERT_WEBHOOK_URL` (default `http://host.docker.internal:8000/alerts`).
- **Load generator:** async httpx, **open-loop** (requests sent at a target arrival rate, not by a fixed number of
  clients), so overload builds a queue and latency grows as in production; endpoint mix, base rate, a daily-shape
  curve compressed to minutes, random bursts, and a seed. Peak rate on the transactions endpoint must exceed its
  no-index capacity (about 75/s) and stay well below its indexed capacity (about 300/s). Modes: `steady`, `variable` (default) and `spike`. Keep it small; no Locust.
  Built (1.4): `scripts/load.py`, base 100/s; variable = ±40% curve over 10 minutes plus 20 s bursts at 1.25x
  about every 4 minutes; 60% of requests hit the transactions endpoint (about 84/s at peak). Measured: the API
  container saturates one CPU core near 200/s; one 200/s run collapsed to about 65/s with 1000 requests in flight.
  Index test (steady 100/s, decision 27): the first run locked the API up, so the API now sheds load past 32
  requests in progress and Postgres is limited to 2 CPUs. With both: transactions p95 16 ms → about 1.4 s, about
  45% of requests answered 503, `ApiHighErrorRate` fires, and recreating the index recovers within 30 s.
- **Business logic** lives in its own modules; route functions stay thin.
- **No Grafana** (decision 19).

## Tasks
### 1.1 Prompt — API, data and admin API
> Read AGENTS.md, docs/MASTER_PROMPT.md, STATUS.md and this file. In `services/demo_app` build the Financial
> Data API on Postgres (`demo_app` DB) with SQLAlchemy 2 and Alembic: the endpoints, tables and admin API in
> the design notes, the feature flags, and `change_events` written by every admin change. Configurable pool
> (`DB_POOL_SIZE`, `DB_POOL_TIMEOUT`) from env, changeable at runtime through the admin API. Seed deterministically
> (Faker with a fixed seed; `transactions` via SQL). Measure the latency of the transactions endpoint with and
> without its index under load, and record the numbers. Tests for every endpoint and admin action.

### 1.2 Prompt — Worker and FX stub
> Add the worker: settlement and reconciliation jobs from `processing_jobs`, a concurrency setting and config
> from `worker_config` (with history). Reconciliation counts mismatches. Add the FX stub service with a
> keyed control endpoint for delay and error rate. Tests for success and failure paths.

### 1.3 Prompt — Metrics, logs and CI
> Instrument the API, worker and stub with the exact metric names in this file. Emit structured JSON logs with a
> small baseline of harmless warnings. Add to `infra/docker-compose.yml`: API, worker and stub containers,
> Prometheus, and Loki + Promtail (or the Docker Loki driver; if both are too heavy, write logs to files and
> record decision 19). Memory limits on all. Explain Prometheus and Loki to the owner briefly. Add a GitHub
> Actions workflow running ruff, mypy and pytest (no secrets needed).

### 1.4 Prompt — Alerts and load
> Add Alertmanager with the six symptom-based rules and `service`/`signal` labels. Alertmanager posts to a webhook
> URL from env (IncidentPilot later). Add `scripts/load.py` with the modes and seed described above. Run the
> `variable` mode for 30 minutes on a healthy stack and confirm no alert fires (tune thresholds if one does).

## Tests
- Every endpoint: success, not found, invalid input. Every admin action: success, wrong key, invalid argument.
- `terminate_blocking_session` refuses a session that is not blocking others.
- Worker: job succeeds, job fails on bad config, concurrency 0 processes nothing, failed job is counted.
- Seed is deterministic (same counts and same first company on two runs).
- Smoke test: scrape `/metrics` and assert every agreed metric name exists.

## Risks
- **RAM:** Prometheus, Loki, Promtail and Alertmanager add up. Set limits early; Loki is optional (decision 19).
- **Index effect too small:** if dropping the index does not slow the endpoint clearly, grow the table or the query cost before Phase 2.
- **False alerts on a healthy stack:** the 30-minute quiet test catches this before faults are built.
- **Promtail on Windows:** it needs the Docker socket or container log paths. If it fails, use the Docker Loki logging driver or log files and record the choice.
- **Port clashes:** ports are fixed in `docs/ARCHITECTURE.md`. Do not change them silently.

## Success criteria (all must be true to close the phase)
- Whole stack starts with one compose command and stays under ~5 GB RAM.
- Prometheus shows every agreed metric; logs are queryable.
- Stopping the API container makes `ApiUnavailable` fire; 30 minutes of `variable` load on a healthy stack fires nothing.
- Dropping the index measurably raises transactions-endpoint p95 under load (numbers recorded).
- CI is green on GitHub; tests pass; STATUS.md updated.

## Checklist
- [x] Read AGENTS.md, MASTER_PROMPT.md, STATUS.md; confirm Phase 0 is closed
- [x] 1.1 API endpoints + Alembic migrations + seeded data + endpoint tests
- [x] 1.1b Pool size/timeout from env and changeable at runtime
- [x] 1.1c Admin API with the catalog actions only; `DEMO_ADMIN_API_KEY` in `.env.example`
- [x] 1.1d Feature flags (8; connection-reuse path built; FX flags take effect in 1.2)
- [x] 1.1e `change_events` written by every admin change
- [x] 1.1f Index effect measured under load and recorded
- [x] 1.2 Worker (settlement, reconciliation, concurrency, config history) with tests
- [x] 1.2b FX stub with keyed control endpoint; `GET /api/fx/quote` with the two FX flags
- [x] 1.3 Prometheus metrics with the agreed names; JSON logs with a harmless baseline
- [x] 1.3b Compose services have memory limits; stack < ~5 GB RAM (measured about 0.7 GB idle; limits total 3.6 GB)
- [x] 1.3c GitHub Actions CI green
- [x] 1.4 Alertmanager with 6 symptom-based rules; webhook URL from env
- [x] 1.4b `scripts/load.py` with steady / variable / spike modes and a seed
- [x] `ApiUnavailable` fires when the API stops; 30 min healthy load fires nothing (verified)
- [x] 1.4c Index test fixed: load shedding past 32 in-flight requests, Postgres limited to 2 CPUs (decision 27)
- [x] `.\tasks.ps1 check` passes; STATUS.md updated; one-line log entry added

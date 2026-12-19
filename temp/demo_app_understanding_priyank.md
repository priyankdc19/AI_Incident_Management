# Understanding the demo app (System A)

Written 2026-12-18, updated after Phase 1 task 1.4 (alerts, load script, load shedding). Phase 1 is complete.

This explains what the demo app is, how it works, what it is built with, and, most importantly, why each part
exists. You do not need finance knowledge. You do need to
understand the operational parts: connection pools, indexes, locks, external dependencies, background workers
and configuration.

## 1. Why this app exists

IncidentPilot (System B) needs something real to investigate. The demo app is a small "production" financial
service that can genuinely break in a dozen realistic ways. Every part of it is there so that a specific failure
has a real cause in real code, produces real metrics and logs, and can be fixed by a real action.

Remember this sentence:

> The demo app is a small financial service designed so that each realistic failure type (connection pool,
> connection leak, missing index, row locks, slow or failing dependency, bad feature flag, worker problems,
> bad data) has a real cause in real code.

The financial story (companies, accounts, transfers, exchange rates) is only there so it looks and behaves like
a believable business application. The numbers do not need to be financially meaningful.

## 2. The running pieces

```
                 HTTP :8001                          HTTP :8003
 users / load  ------------>  Financial Data API  ------------>  FX rate stub
 script                       (FastAPI, uvicorn)                 (fake external provider)
                                     |
                                     | SQL (request pool, control pool)
                                     v
                              PostgreSQL "demo_app"  <---- SQL ---- Worker
                                                                    (settlement and
                                                                     reconciliation jobs)

 Observability (tasks 1.3 and 1.4):
   Prometheus :9090  --reads /metrics every 5 s-->  API :8001/metrics, worker :8004/metrics
   Prometheus  --alert rules fire-->  Alertmanager :9093  --webhook-->  IncidentPilot :8000/alerts (Phase 5)
   API and worker  --write JSON log files-->  shared volume  --Alloy reads-->  Loki :3100
```

Everything runs as Docker containers in one Compose project called `incidentpilot`. One command starts it all:

```powershell
.\tasks.ps1 up      # builds the demo-app image and starts every container
.\tasks.ps1 down    # stops them (data is kept in Docker volumes)
```

| Container | What it does | Memory limit |
|---|---|---|
| `postgres` | Stores all data (databases `demo_app` and `incidentpilot`); also limited to 2 CPUs (section 8.11) | 512 MB |
| `qdrant` | Vector database for RAG (used from Phase 4) | 1 GB |
| `demo-setup` | Runs once at start: applies migrations, seeds if the database is empty, then exits | 256 MB |
| `demo-api` | Public API and admin API on port 8001 | 384 MB |
| `demo-worker` | Runs background jobs; its metrics are on port 8004 | 256 MB |
| `fx-stub` | Pretends to be an external exchange-rate provider on port 8003 | 128 MB |
| `prometheus` | Collects and stores metrics on port 9090 | 384 MB |
| `loki` | Stores log lines on port 3100 | 384 MB |
| `alloy` | Reads the app's log files and sends them to Loki | 256 MB |
| `alertmanager` | Receives firing alerts from Prometheus and posts them to a webhook, on port 9093 | 128 MB |

The whole stack uses about 0.7 GB when idle and about 1 GB under load. Memory limits stop one container from starving the others on your
16 GB laptop.

All the containers for the demo app (API, worker, FX stub, setup) use the same image, built from
`services/demo_app/Dockerfile`; only the command differs. `demo-setup` is a "one-shot" container: the API and worker
wait until it has finished successfully (`depends_on ... service_completed_successfully`), so they never start on a
database without tables.

You can still run the pieces outside Docker for debugging. Stop the matching container first, or the port is taken:

| Command | What it does |
|---|---|
| `uv run python -m demo_app setup` | Migrate, then seed if the database is empty (what `demo-setup` runs) |
| `uv run python -m demo_app migrate` | Only create or update the tables (Alembic) |
| `uv run python -m demo_app seed [--reset]` | Only load the deterministic data; `--reset` deletes existing data first |
| `uv run python -m demo_app serve` | API on 8001 |
| `uv run python -m demo_app worker` | Worker |
| `uv run python -m demo_app fx-stub` | FX stub on 8003 |

## 3. Technologies used, and why

| Technology | What it is | Why we use it |
|---|---|---|
| **FastAPI** | Python web framework | Defines the API routes; validates input with Pydantic; generates the `/docs` page |
| **uvicorn** | Web server | Runs the FastAPI app and listens on a port |
| **Pydantic v2** | Data validation library | Every request and response is a typed model; invalid input becomes a 422 error automatically |
| **pydantic-settings** | Config from env vars | `Settings` reads `.env` (database user, pool size, keys) |
| **SQLAlchemy 2** | Database toolkit | Defines tables as Python classes, builds queries, and manages connection pools |
| **psycopg 3** | Postgres driver | The low-level library SQLAlchemy uses to talk to Postgres |
| **Alembic** | Migration tool | Each change to the table structure is a numbered file (`0001`, `0002`); `migrate` applies new ones |
| **Faker** | Fake data generator | Company names and countries, from a fixed seed so the data is always the same |
| **httpx** | HTTP client | The API uses it to call the FX stub |
| **PostgreSQL 16** | Database | Real SQL, real locks, real indexes; needed for realistic faults |
| **prometheus-client** | Python metrics library | Counts requests, times them, and serves them on `/metrics` |
| **Prometheus** | Metrics database | Reads every `/metrics` page every 5 seconds and stores the numbers over time; alerts are rules over them |
| **Loki** | Log database | Stores log lines with labels (`service`, `level`) so they can be searched |
| **Grafana Alloy** | Log shipper | Reads the app's log files and pushes them to Loki |
| **Alertmanager** | Alert router | Groups firing alerts and sends them (and later "resolved") to a webhook URL |
| **Docker + Compose** | Containers | Every service runs in its own container with a memory limit; one command starts all |
| **GitHub Actions** | CI | Runs ruff, mypy and pytest on every push, with its own throwaway Postgres |
| **pytest** | Test runner | 100 tests against a throwaway `demo_app_test` database |

## 4. Where the code lives

All code is in `services/demo_app/src/demo_app/`.

| File | Responsibility |
|---|---|
| `settings.py` | Startup settings from env (`Settings`), including the database URL |
| `models.py` | Table definitions (SQLAlchemy classes) |
| `db.py` | The two connection pools, pool resizing, and the "held connections" used by the leak |
| `runtime_config.py` | Live config: pool size, worker concurrency and feature flags, refreshed every 5 seconds |
| `banking.py` | Business logic: list companies, financials, transactions, transfers, jobs |
| `api.py` | Public routes (thin: they call `banking.py` and `fx.py`) |
| `admin_ops.py` | The admin actions (exactly the remediation catalog) |
| `admin_api.py` | Admin routes, protected by the `X-Admin-Key` header |
| `deps.py` | FastAPI dependencies: load shedding (`admit`), database session, config, admin key check, actor header |
| `fx.py` | FX quotes: calling the provider, caching rates, rounding |
| `fx_stub.py` | The fake FX provider app |
| `worker.py` | The background worker |
| `seed.py` | Deterministic seed data and the list of feature flags |
| `app.py` | Builds the FastAPI app, starts and stops engines, maps database errors to responses, `/health` and `/metrics`, and the request middleware (trace id, metrics, one log line per request) |
| `metrics.py` | Every metric definition, in two registries (API and worker) |
| `logging_setup.py` | JSON log format, the trace id, and writing to stdout and a log file |
| `__main__.py` | The command line (`setup`, `migrate`, `seed`, `serve`, `worker`, `fx-stub`) |
| `migrations/` | Alembic migrations (`0001` initial schema, `0002` job results) |

Tests are in `services/demo_app/tests/`. Outside the package:

| File | Responsibility |
|---|---|
| `services/demo_app/Dockerfile` | Builds the one image used by the API, worker, stub and setup containers |
| `infra/docker-compose.yml` | Defines every container, port, volume and memory limit |
| `infra/prometheus/prometheus.yml` | Which `/metrics` pages Prometheus reads, how often, and where to send alerts |
| `infra/prometheus/alerts.yml` | The six alert rules (section 10) |
| `infra/alertmanager/alertmanager.yml` | How alerts are grouped and the webhook they go to |
| `infra/loki/loki.yml` | Loki storage and 3-day retention |
| `infra/alloy/config.alloy` | Which log files Alloy reads and which labels it adds |
| `.github/workflows/ci.yml` | The CI pipeline |
| `scripts/load.py` | The load generator (section 10.3); its tests are in `scripts/tests/` |

## 5. The data

| Table | Rows after seed | Meaning |
|---|---|---|
| `companies` | 100 | Business customers |
| `financial_records` | 5,000 | 50 quarterly reports per company (revenue, income, assets, liabilities, cash) |
| `accounts` | 10,000 | Money accounts; each company has accounts in all five currencies (USD, EUR, GBP, CHF, JPY) |
| `transactions` | 2,000,000 | Money movements; the big table (233 MB) that makes the index matter |
| `processing_jobs` | 0 at start | Background jobs: queued, running, done or failed |
| `worker_config_versions` | 1 | Every worker config ever applied; the highest id is current |
| `feature_flags` | 8 | On/off switches for code paths |
| `service_config` | 0 at start | Runtime overrides (pool size, worker concurrency) |
| `change_events` | 0 at start | A log of config and operational changes: who changed what, when |

**Deterministic seed:** the same seed always produces exactly the same data. Companies come from Faker with a
fixed seed. Accounts and transactions are generated inside Postgres from arithmetic on the row number, which is
why 2 million rows load in about 5 seconds. Repeatable data matters for testing and for comparing evaluation runs.

## 6. The public API

Try these at http://127.0.0.1:8001/docs while the stack is running.

| Endpoint | What it does | Fault it relates to |
|---|---|---|
| `GET /health` | Liveness check, no database, never shed | `api_down` (it stops answering) |
| `GET /api/companies` | List companies | Pool faults (needs a connection) |
| `GET /api/financials/{id}` | A company's quarterly reports | Pool faults |
| `GET /api/accounts/{id}/transactions` | Latest transactions of an account (uses the index) | `missing_index` |
| `POST /api/transfers` | Move money between two accounts of the same currency | `lock_contention` |
| `GET /api/fx/quote?from=USD&to=EUR&amount=100` | Convert money using provider rates | `fx_provider_slow`, `fx_provider_errors`, `bad_feature_flag` |
| `POST /api/processing-jobs` | Queue a settlement or reconciliation job | Worker faults |
| `GET /api/processing-jobs/{id}` | Job status and result | Worker faults |

Error codes you will see:
- **404:** not found.
- **409:** insufficient funds.
- **422:** invalid input.
- **502:** the FX provider failed.
- **503:** the database pool was busy, the database timed out, or the API shed the request because too many were
  already in progress (section 8.10).
- **504:** the FX provider timed out.
- **500:** a bug, for example the rounding flag.

Every response carries an `X-Request-ID` header. If you send one, the app reuses it; otherwise it makes one up.
The same id appears as `trace_id` in that request's log line, so you can follow one request through the logs.

## 7. The admin API: how fixes are applied

Every admin route needs the `X-Admin-Key` header, which must equal `DEMO_ADMIN_API_KEY` from `.env`. The optional
`X-Actor` header names who made the change.

| Admin route | Catalog action | Fixes |
|---|---|---|
| `GET /admin/config` | (read only) | Shows pool size, concurrency, flags and worker config |
| `PUT /admin/config/db-pool` | `set_db_pool_size` | none (a tempting wrong fix) |
| `PUT /admin/config/concurrency-limit` | `set_api_concurrency_limit` | `api_concurrency_limit_too_low` |
| `PUT /admin/flags/{name}` | `set_feature_flag` | `db_connection_leak`, `bad_feature_flag`, FX faults (turn on cached rates) |
| `POST /admin/worker-config/restore` | `restore_worker_config` | `worker_bad_config` |
| `PUT /admin/worker/concurrency` | `set_worker_concurrency` | `worker_paused` |
| `POST /admin/indexes/{name}/recreate` | `recreate_index` | `missing_index` |
| `POST /admin/sessions/{pid}/terminate` | `terminate_blocking_session` | `lock_contention` |

**IMPORTANT:** the admin API exposes exactly the actions in the remediation catalog and nothing else. Later,
IncidentPilot's remediation MCP server will call these routes, and only after a human approval.

Every admin change writes a row to `change_events`, for example
`config update: db_pool_size=3, actor=incidentpilot`. IncidentPilot will read this history through the
`get_recent_changes` tool. In Phase 2 the fault controller will also add routine changes and decoys, so "blame
the latest change" stops working.

## 8. The operational concepts you must understand

These matter more than any financial term. Each one is a common real-world cause of incidents.

### 8.1 Connection pool
- **Why a pool:** opening a database connection is slow, so the app keeps a fixed set of open connections and lends one to each request.
- **Size:** set by `db_pool_size`, 10 by default.
- **When it's full:** a new request waits up to `db_pool_timeout` (5 s) for a free connection, then fails with 503.
- **What it looks like:** requests get slow, then time out, even though the database itself is fine.
- **Two pools:**
  - The **request pool** serves API requests.
  - A small **control pool** of 2 connections serves admin work and config refresh, so a fix can still be applied when the request pool is full.
- **In Postgres:** each connection shows its `application_name` (`demo-api`, `demo-api-control`, `demo-worker`). IncidentPilot will look at this with `get_db_activity`.

### 8.2 Connection leak
- **The bug:** a connection is borrowed and never returned.
- **How we build it:** with the flag `conn_reuse_v2` on, one request in 20 keeps its connection "for reuse" and never gives it back.
- **What it looks like:**
  - The pool slowly fills up.
  - The leaked connections show as "idle in transaction" in Postgres.
  - Latency worsens over time.
- **Why restarting only helps briefly:** a restart frees the connections, but the leak starts again.
- **Why a bigger pool doesn't fix it:** it only delays the problem.
- **The real fix:** switch the flag off, which releases the held connections.
- **Why it's a good test case:** it looks like `api_concurrency_limit_too_low` (both end in "too many requests in progress" 503s) but has a different cause and fix.

### 8.3 Index
- **What it is:** a lookup structure, like the index at the back of a book. `ix_transactions_account_created` lets Postgres find one account's latest transactions in 0.2 ms.
- **Without it:** Postgres reads all 2 million rows (a "sequential scan"), about 29 ms per query using 3 CPU workers.
- **Measured effect:** endpoint capacity drops from about 300 to about 75 requests per second.
- **Under the load script (task 1.4, 100 requests/s):** the endpoint's p95 goes from 16 ms to about 1.4 s, and about
  45% of all requests are shed with a 503 (section 8.10). `ApiHighErrorRate` fires about 80 seconds after the drop.
- **When it shows:** only under load. That's realistic: missing indexes often pass tests and only hurt in production.
- **Fix:** recreate the index (1–3 seconds when idle, about 15 seconds under load). The API recovers within 30 s.

### 8.4 Row locks and lock contention
- **Why transfers lock rows:** a transfer locks both account rows (`SELECT ... FOR UPDATE`) so two transfers cannot corrupt a balance. It always locks the lower account id first, so two transfers can never deadlock.
- **The fault:** another session holds a lock and never finishes, so every transfer touching those rows waits.
- **What it looks like:**
  - Writes time out after the 10 s statement timeout.
  - Reads stay fine.
  - Postgres shows "blocked sessions".
- **Fix:** end the blocking session. The admin API only allows this if the session really is blocking others and is not a superuser (database administrator) session.

### 8.5 Statement timeout
Every query is cancelled after 10 seconds (`db_statement_timeout_ms`). This keeps stuck requests from hanging
forever and turns them into visible errors (503).

### 8.6 External dependency (the FX stub)
- **What it is:** FX means foreign exchange. A stub is a small fake service.
- **Why a fake:** real apps call outside providers, and those providers fail. Ours is local and controllable.
- **Control endpoint:** `PUT /control` on the stub, with the `X-Control-Key` header, can add delay (`delay_seconds`) or errors (`error_rate`). Phase 2 uses this to inject faults.
- **How the API reacts:** it calls the stub with a 10 s timeout; provider errors become 502 and timeouts become 504.
- **Slow provider:** each waiting call occupies a server thread, so it can slow the whole API. This "cascading failure" is a classic real-world pattern.
- **Last good rates:** the API keeps them in memory. With the `fx_cached_rates` flag on, it serves those instead of calling the provider. That's the fix for both FX faults.

### 8.7 Feature flags
- **What they are:** switches that turn code paths on or off without a deployment.
- **The 8 flags:** they have neutral product names, and most are harmless.
- **The three that matter:**
  - `conn_reuse_v2`: the leaking connection path.
  - `fx_rounding_v2`: a new rounding rule whose table forgets JPY and CHF, so any quote from or to those currencies fails with a 500 and a `KeyError` (about 70% of quotes, enough to trip the 5% error alert). That's the "bad feature flag" fault.
  - `fx_cached_rates`: serve cached exchange rates.
- **IMPORTANT:** flag names never mention a fault. The agent must find out which flag is to blame from evidence.

### 8.8 Runtime config that survives a restart
- **Where it's stored:** pool size, worker concurrency and flags live in Postgres (`service_config`, `feature_flags`), not only in environment variables.
- **Why this matters:** a restart does not undo a bad config change. Otherwise "restart the API" would fix every config fault, and the benchmark would reward a lazy answer.
- **How changes apply:**
  - Admin changes apply immediately.
  - Changes written directly to the database are picked up within 5 seconds by a background thread (the "config watcher").
  - Phase 2 uses direct writes for "out-of-band" changes that leave no change event.

### 8.9 Background worker
- **Concurrency:** the worker has 8 slots. Only the first `worker_concurrency` of them (default 2) take jobs. Setting it to 0 pauses the worker without stopping the process.
- **Claiming jobs:** jobs are claimed with `FOR UPDATE SKIP LOCKED`, a standard Postgres pattern that lets several workers take different jobs safely.
- **Config check:** every job validates the current worker config. A bad config fails the job with a clear error, for example `ratio_precision: Input should be less than or equal to 8`.
- **Known good:** a config version under which a job succeeds is marked "known good". `restore_worker_config` returns to the latest known-good version.
- **Settlement job:** a company's profit margin, debt ratio and cash ratio over recent quarters, plus its balance in one currency.
- **Reconciliation job:** checks every transaction added since the last check (tracked by a "watermark", the last row id checked). It counts:
  - negative or zero amounts;
  - unknown kinds;
  - transfers whose "out" and "in" sums don't match.

  An advisory lock makes sure two reconciliations never run at once.
- **Scheduling:** the worker queues a reconciliation job every 60 seconds. If the worker is paused, jobs pile up: that's the `JobBacklogGrowing` symptom.

### 8.10 Load shedding (added in task 1.4)
- **The idea:** when a service is already as busy as it can usefully be, it is better to say "no" at once to extra
  requests (a fast 503) than to let them wait in a queue. Real services do this to protect themselves.
- **How ours works:** the dependency `admit` in `deps.py` counts requests in progress. Past
  `MAX_IN_FLIGHT_REQUESTS` (32) it answers 503 immediately and the log line gets
  `"rejected": "too many requests in progress"`. The count is published as `http_requests_in_flight`.
- **Why 32:** the API runs normal (non-async) endpoints on a pool of 40 worker threads. Keeping the limit below 40
  means there is always a free thread for health checks, metrics and admin calls.
- **Never shed:** `/health`, `/metrics` and `/admin/*`. Prometheus must keep seeing an overloaded API, and a fix must
  still be applicable while the API is under pressure.
- **On a healthy day** it never triggers: the 30-minute quiet test peaked at 7 requests in progress.

### 8.11 Why Postgres is limited to 2 CPUs (added in task 1.4)
- The Docker VM has 6 CPUs. Without the index, Postgres scanned so hard that it used about 520% CPU, nearly all of
  them, and starved everything else, including the network path into the API.
- With `cpus: 2` in Compose, an expensive query plan saturates the database, not the whole machine. The slowness
  then shows up where the agent can see it: in the API's metrics and logs.
- Section 10.4 tells the full story of how this was found.

## 9. Observability: how the app reports what it is doing

IncidentPilot will never be told what is wrong. Everything it learns comes from what the app reports: **metrics**
(numbers over time), **logs** (text lines about single events) and the database. So this part is as important as
the app itself.

### 9.1 Metrics and Prometheus
- **What a metric is:** a number with a name and labels, for example
  `http_requests_total{endpoint="/api/companies", status="200"} 20`.
- **How they are published:** the API serves all its metrics at http://127.0.0.1:8001/metrics and the worker at
  http://127.0.0.1:8004/metrics. Open them in a browser; it's plain text.
- **How Prometheus uses them:** every 5 seconds it reads both pages and stores each number with a timestamp. That
  history lets you ask questions like "how fast were requests in the last 5 minutes?". Try it at
  http://127.0.0.1:9090 (Status → Targets shows whether it can reach the API and worker).
- **The three kinds:**
  - a **counter** only goes up (requests, failed jobs); you look at how fast it grows with `rate()`;
  - a **gauge** goes up and down (connections in use, jobs waiting);
  - a **histogram** counts durations in buckets, which is how p95 latency is calculated.
- **Endpoint labels use the route template** (`/api/financials/{company_id}`), not the real path
  (`/api/financials/3`). Otherwise every company id would create a new series and Prometheus would fill up.
- **The API and worker publish separately**, so the API never reports worker numbers as zeros, or the other way round.

The metric names are fixed: alerts, MCP tools and datasets all depend on them.

| Metric | Kind | Published by | What it tells you |
|---|---|---|---|
| `http_request_duration_seconds{endpoint}` | Histogram | API | How long requests take, per endpoint |
| `http_requests_total{endpoint,status}` | Counter | API | How many requests, per endpoint and status code |
| `http_requests_in_flight` | Gauge | API | Requests being served right now (the load-shedding count) |
| `db_pool_in_use` | Gauge | API | Connections currently borrowed from the request pool |
| `db_pool_size` | Gauge | API | The configured pool size |
| `dependency_request_duration_seconds{dependency}` | Histogram | API | How long calls to the FX provider take |
| `dependency_requests_total{dependency,status}` | Counter | API | FX provider calls by result (`200`, `503`, `timeout`) |
| `jobs_processed_total{job_type}` | Counter | Worker | Jobs that finished |
| `jobs_failed_total{job_type}` | Counter | Worker | Jobs that failed |
| `job_queue_depth` | Gauge | Worker | Jobs waiting (checked every 5 seconds) |
| `reconciliation_mismatches_total` | Counter | Worker | Problems found by reconciliation |

Some Prometheus queries to try:

```
sum by (endpoint, status) (rate(http_requests_total[1m]))      # requests per second
histogram_quantile(0.95, sum by (le, endpoint) (rate(http_request_duration_seconds_bucket[5m])))   # p95
db_pool_in_use / db_pool_size                                   # how full the pool is
```

### 9.2 Logs, Alloy and Loki
- **Format:** every log line is one JSON object, so a machine can read it:

  ```json
  {"timestamp": "2026-12-18T10:25:51Z", "service": "demo-api", "level": "warning",
   "message": "GET /api/financials/99999 404", "trace_id": "c20a7bb2e6bb4eca",
   "endpoint": "/api/financials/{company_id}", "status": 404, "duration_ms": 2.3}
  ```

- **What gets logged:**
  - one line per API request: `info` for success, `warning` for 4xx, `error` for 5xx;
  - database problems: "database connection unavailable" (pool full) and "database query canceled" (timeout);
  - unexpected exceptions with `error_type` and `stack`, for example the `KeyError` from the rounding flag;
  - FX provider failures and timeouts;
  - worker jobs done or failed (with the reason), and reconciliation mismatches.
- **Harmless warnings are normal.** A real system always has some 4xx warnings. The load script sends about 3%
  invalid requests on purpose (404s and 422s), so the agent has to tell normal noise from real trouble.
- **The path a log line takes:**
  1. the API and worker write each line to stdout and to a file on a shared Docker volume (`app_logs`);
  2. **Alloy** reads new lines from those files, labels them by `service` and `level`, and sends them to Loki;
  3. **Loki** stores them for 3 days and answers queries such as `{service="demo-api", level="error"}`.
- **Why files and Alloy, not Promtail:** Grafana deprecated Promtail, and collecting container logs directly needs
  the Docker socket, which only the fault controller may use (decision 25).
- **The FX stub's logs are not collected** on purpose. It plays a provider outside the company, so in real life
  you couldn't see its internals either. You only see it from the API's side, through the `dependency_*` metrics.

See logs yourself with `docker compose -f infra/docker-compose.yml logs -f demo-api` (direct), or ask Loki:
http://127.0.0.1:3100/loki/api/v1/query_range?query={service="demo-api"}

### 9.3 Which signal shows which fault

| Fault | Where the evidence shows |
|---|---|
| `api_down` | Prometheus cannot reach `demo-api` (`up == 0`) |
| `api_concurrency_limit_too_low` | `http_requests_in_flight` pinned at a low `http_requests_in_flight_limit`, latency and pool use low; "too many requests in progress" logs |
| `db_connection_leak` | `db_pool_in_use` climbing over time at normal traffic; "idle in transaction" sessions in Postgres |
| `missing_index` | `/api/accounts/{account_id}/transactions` slow and shed (503 with `rejected`); Postgres CPU high; pool not the cause |
| `lock_contention` | `/api/transfers` slow or 503 with "database query canceled"; reads fine |
| `fx_provider_slow` | `dependency_request_duration_seconds` high; quote endpoint slow |
| `fx_provider_errors` | `dependency_requests_total{status="503"}` rising; quote 502s |
| `bad_feature_flag` | Quote 500s with `KeyError` in logs, only for some currencies |
| `worker_bad_config` | `jobs_failed_total` rising; "invalid worker configuration" logs |
| `worker_paused` | `job_queue_depth` rising, `jobs_processed_total` flat, no errors |
| `bad_input_batch` | `reconciliation_mismatches_total` rising |

### 9.4 Viewing the data in Postgres

```powershell
docker exec -it incidentpilot-postgres-1 psql -U <POSTGRES_USER from .env> -d demo_app
```

Useful queries: `SELECT * FROM change_events ORDER BY id DESC LIMIT 10;`,
`SELECT pid, application_name, state, wait_event_type FROM pg_stat_activity WHERE datname = 'demo_app';`
(this is what `get_db_activity` will look at). A GUI such as DBeaver works too: host `127.0.0.1`, port 5432.

## 10. Alerts and load (task 1.4)

### 10.1 The six alerts
An alert is a rule over the metrics: "if this query is true for this long, fire". The rules are in
`infra/prometheus/alerts.yml`. Each one names only a **symptom**, never a cause, and the latency and error alerts
cover the whole API, not one endpoint. Finding *where* and *why* is IncidentPilot's job (decision 26).

| Alert | Fires when | Signal |
|---|---|---|
| `ApiUnavailable` | Prometheus cannot scrape the API for 30 s | availability |
| `ApiHighErrorRate` | More than 5% of API requests return 5xx, for 1 min | errors |
| `ApiHighLatency` | API-wide p95 above 1 s, for 1 min | latency |
| `JobFailureRate` | More than 20% of jobs fail over 2 min, for 1 min | errors (worker) |
| `JobBacklogGrowing` | More than 20 jobs waiting and the queue grew by 10 in 3 min, for 1 min | backlog |
| `ReconciliationMismatch` | Reconciliation found any problem in the last 5 min | data |

**Pending and firing:** when a rule first becomes true the alert is *pending*. Only if it stays true for the whole
`for` time does it become *firing*. This stops one slow second from waking anyone up.

### 10.2 How an alert travels
1. Prometheus checks every rule every 5 seconds.
2. A firing alert goes to **Alertmanager** (port 9093). It groups alerts by name and service, waits 10 s to
   collect related ones, then sends them in one message.
3. Alertmanager posts that message as JSON to a **webhook**: a URL that receives HTTP POSTs. The URL comes from
   `ALERT_WEBHOOK_URL` in `.env` (default `http://host.docker.internal:8000/alerts`, IncidentPilot's API from Phase 5).
   `host.docker.internal` is how a container reaches a program on your Windows machine.
4. When the problem clears, Alertmanager sends the same alert again with status `resolved`.

You can watch alerts at http://127.0.0.1:9090/alerts (Prometheus) and http://127.0.0.1:9093 (Alertmanager).

### 10.3 The load script
Without traffic nothing is ever slow, so faults would be invisible. `scripts/load.py` plays the users:

```powershell
uv run python scripts/load.py                                  # variable load, forever, Ctrl+C to stop
uv run python scripts/load.py --mode steady --rate 100 --duration 300
uv run python scripts/load.py --mode spike --spike-at 60 --spike-multiplier 2
```

- **Open-loop:** requests are sent at a target rate (random Poisson arrivals) whether or not earlier ones have
  answered. Real users don't wait for each other, so if the API slows down a queue builds up, as in production.
  A "closed-loop" tool with a fixed number of clients would quietly slow down with the API and hide the problem.
- **Modes:** `steady` (a fixed rate), `variable` (the default: a ±40% "daily" curve squeezed into 10 minutes,
  plus 20-second bursts at 1.25x about every 4 minutes) and `spike` (a short jump, used later for `transient_spike`).
- **Mix:** 60% transactions, 10% financials, 10% FX quotes, 8% transfers, 7% companies, 2% jobs, 3% invalid.
  Transfers use two accounts 500 ids apart, which always share a currency.
- **Seeded:** `--seed 7` gives the same sequence of requests every time, so runs can be compared.
- **Sized to the machine:** the base rate is 100/s. The API is one process and saturates one CPU core near 200/s,
  so the variable peak stays at about 140/s (175/s in bursts). Transactions alone reach about 84/s at peak, above
  their no-index capacity (about 75/s), so the missing index is felt.
- **Output:** one line per interval with target and actual rate, p50, p95, 5xx, 4xx, failed, in flight, dropped.

**Verified results (task 1.4):**

| Test | Result |
|---|---|
| 30 minutes of `variable` load on a healthy stack | No alert fired or went pending; p95 58 ms; 0 server errors |
| Stop the API container | `ApiUnavailable` fired after about 11 s and reached the webhook; `resolved` after restart |
| Drop the index at 100/s | p95 16 ms → about 1.4 s on transactions; `ApiHighErrorRate` fired; recreate fixed it |

### 10.4 What we learned: the index test that locked the API up
This is a good story for an interview, because it is a real production failure pattern.

**What happened.** The first time the index was dropped under 100 requests/s, latency rose for about two minutes,
then the API stopped answering completely. Prometheus could not scrape it, so `ApiUnavailable` fired, not a latency
or error alert. Recreating the index did not help; only restarting the container did.

**Why. Two causes made each other worse:**
1. **Requests nobody was waiting for.** Each slow request held one of the API's 40 worker threads. New requests
   queued behind them. The load script gave up after 15 seconds, but the API kept the abandoned requests in its
   queue and still served them, some after 240 seconds. Memory reached 368 of 384 MB and even `/health` waited
   in line. Once the queue is that long it never drains, because new requests keep arriving faster than old ones
   finish. This is called a **metastable failure**: the system stays broken even after the trigger is removed.
2. **The database ate the machine.** The sequential scans pushed Postgres to about 520% CPU, nearly the whole
   6-CPU Docker VM. Requests then queued before they even reached the app, where its metrics could not see them.
   That's why the first fix alone (load shedding) did not fully work.

**Why it mattered.** For Phase 2 the missing index would have been a fault whose symptom looks like an outage, and
whose own correct fix (recreate the index) does not work. That would make the benchmark unfair and misleading.

**The fix (decision 27).**
- Load shedding (section 8.10): past 32 requests in progress, answer 503 at once. No queue of abandoned requests.
- Postgres limited to 2 CPUs (section 8.11): the database becomes the bottleneck, not the machine.

**After the fix:** the API stays reachable, the problem shows as slow transactions plus shed 503s,
`ApiHighErrorRate` fires, and recreating the index recovers everything within 30 seconds without a restart.

## 11. How this maps to the 12 faults (Phase 2)

| Fault | Where the cause lives in this app | Symptom |
|---|---|---|
| `api_down` | API container stopped | `ApiUnavailable` |
| `api_concurrency_limit_too_low` | `service_config.max_in_flight_requests` set to 2–4 | Fast 503s |
| `db_connection_leak` | Flag `conn_reuse_v2` on | Latency growing over time |
| `missing_index` | `ix_transactions_account_created` dropped | Errors (shed 503s) and latency on one endpoint under load |
| `lock_contention` | A session holding row locks on accounts | Transfer timeouts; reads fine |
| `fx_provider_slow` | Stub `delay_seconds` raised | Latency on quotes |
| `fx_provider_errors` | Stub `error_rate` raised | 502s on quotes |
| `bad_feature_flag` | Flag `fx_rounding_v2` on | 500s on quotes from or to JPY/CHF |
| `worker_bad_config` | Invalid new worker config version | Failed jobs |
| `worker_paused` | `worker_concurrency` = 0 | Backlog grows, no errors |
| `bad_input_batch` | Invalid rows inserted in `transactions` | Reconciliation mismatches (answer: escalate) |
| `transient_spike` | Short burst of traffic | Latency that clears (answer: do nothing) |

Five faults show up as "the API is slow". The agent can only tell them apart with specific evidence:

| Evidence | Points to |
|---|---|
| Requests in progress and the in-flight limit | `api_concurrency_limit_too_low` |
| Connections stuck "idle in transaction" | `db_connection_leak` |
| One slow endpoint | `missing_index` |
| Blocked sessions | `lock_contention` |
| Slow calls to the FX provider | `fx_provider_slow` |

That's what makes the benchmark more than a lookup table.

## 12. How it is tested

- **Commands:** `.\tasks.ps1 check` runs ruff, mypy strict and pytest. Docker must be running.
- **A real throwaway database:** the tests create `demo_app_test`, apply the migrations, load small seed data, and delete the database at the end. Your real `demo_app` data is never touched.
- **What's covered:**
  - every endpoint: success, not found, invalid input;
  - every admin action, plus wrong or missing keys;
  - pool exhaustion giving 503 while admin still works;
  - the leak flag holding and releasing connections;
  - config surviving a restart;
  - a real blocking lock released by the terminate action;
  - worker success and failure, known-good marking, concurrency limits, reconciliation;
  - FX success, errors, timeouts, the cached and rounding flags;
  - seed determinism;
  - every agreed metric name exists, endpoint labels use route templates, worker and API metrics stay separate;
  - log lines are JSON with the trace id, and pool timeouts and unexpected errors are logged with their type;
  - requests over the in-flight limit are shed with 503 while health and admin still answer;
  - the load script: same seed gives the same requests, the endpoint mix, transfer pairs, and the three modes.
- **CI:** on every push GitHub Actions starts its own Postgres container and runs the same checks, so a broken
  commit shows a red cross on GitHub.

## 13. What comes next: Phase 2

Phase 1 is complete: the app, its data, metrics, logs, alerts and load all work, and CI is green.

Phase 2 builds the **fault controller**, a separate service (port 8002) that injects each of the 12 faults for
real, records the ground truth (which fault, when, with which parameters) where agents can never read it, and
checks that every fault can be injected, noticed by an alert and fixed by its catalog action. It also adds noise:
routine changes and decoys in `change_events`, so the most recent change is not always the cause. It is the only
service allowed to use the Docker socket (for example to stop the API container for `api_down`).

## 14. Glossary

| Term | Meaning |
|---|---|
| FX | Foreign exchange, converting between currencies |
| Stub | A small fake replacement for a real service |
| Settlement | Background calculation of a company's figures |
| Reconciliation | Checking that the books add up |
| Migration | A versioned change to the database structure |
| Seed | Initial fake data |
| Connection pool | A fixed set of reusable database connections |
| Index | A lookup structure that makes finding rows fast |
| Sequential scan | Reading every row because no index helps |
| Row lock | A lock that makes other writers wait for a row |
| Statement timeout | The maximum time a query may run |
| Feature flag | An on/off switch for a code path |
| Out-of-band change | A change made outside the normal tools, leaving no change record |
| Open-loop load | Requests sent at a fixed rate whatever the response time |
| p95 latency | 95% of requests are faster than this |
| Metric | A named number over time, such as requests per second |
| Counter / gauge / histogram | A number that only rises / that goes up and down / that counts durations in buckets |
| Scrape | Prometheus reading a `/metrics` page |
| Trace id | An id that follows one request through every log line it produces |
| Container | An isolated process with its own files, started from an image |
| Image | A packaged app with everything it needs to run |
| Volume | Docker storage that survives when a container is removed |
| CI | Continuous integration: automatic checks on every push |
| Alert rule | A metric query that fires an alert when it stays true for a set time |
| Pending / firing | An alert whose rule is true but not yet for long enough / for long enough |
| Alertmanager | The service that groups firing alerts and sends them on |
| Webhook | A URL that receives an HTTP POST when something happens |
| Load shedding | Rejecting extra requests at once when already at capacity |
| Metastable failure | A failure that keeps going after its trigger is gone, such as a queue that never drains |
| Poisson arrivals | Requests arriving at random moments but at a steady average rate, like real users |

## 15. Check yourself

If you can answer these, you understand the app well enough for this project and for an interview:

1. Why does the app have two connection pools?
2. Why is restarting the API not a real fix for `api_concurrency_limit_too_low`?
3. How would you tell a connection leak apart from a pool that is simply too small?
4. Why does a missing index only cause an alert under enough load?
5. What happens to other endpoints when the FX provider becomes slow, and why?
6. Why do feature flags have neutral names?
7. How does the worker know which config version is "known good"?
8. Why is "escalate" the right answer for bad input data, instead of a fix?
9. Why does the endpoint label use `/api/financials/{company_id}` and not the real id?
10. Which metric would show a paused worker, when there are no errors at all?
11. Why are the FX stub's logs deliberately not collected?
12. Why must the API and worker wait for `demo-setup` to finish before starting?
13. Why does no alert name an endpoint or a cause?
14. Why is an open-loop load script more realistic than a fixed number of clients?
15. In the first index test, why did recreating the index not bring the API back?
16. Why are `/health`, `/metrics` and `/admin/*` never shed?
17. What is the difference between a pending and a firing alert?

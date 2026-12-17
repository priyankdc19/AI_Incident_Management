# Phase 1 — Demo financial application (System A) (3 days)

**Goal:** a small, realistic "production" app that IncidentPilot can watch and that can genuinely fail.
**ADLC/FDE concepts:** business context, observability foundations, production realism.
**Depends on:** Phase 0 (Postgres running, `demo_app` database exists).

## Deliverables
- `services/demo_app`: Financial Data API (FastAPI, port 8001) and a background worker.
- Postgres `demo_app` schema via Alembic, seeded with 100 companies and 5,000 financial records (Faker, fixed seed).
- Prometheus metrics, JSON logs in Loki, Alertmanager with three alert rules.
- `scripts/load.py` traffic generator.
- Compose services with memory limits; whole stack near 5 GB.

## Design notes
- **Tables:** `companies`, `financial_records`, `processing_jobs` (status: queued, running, done, failed),
  `worker_config` (single row the fault controller can change), and `change_events`.
- **IMPORTANT:** `change_events` (timestamp, kind, description, actor) records config and deployment changes.
  Phase 4 exposes it as the `get_recent_changes` MCP tool, and Phase 2 faults must write to it as a normal config change would.
- **Config knobs from env:** `DB_POOL_SIZE`, `DB_POOL_TIMEOUT`. Faults change these later, so no literals in code.
- **Metrics (exact names, used by alerts, MCP and datasets):** `http_request_duration_seconds` (histogram),
  `http_requests_total{status}`, `db_pool_in_use`, `db_pool_size`, `jobs_processed_total`, `jobs_failed_total`.
- **Logs:** JSON with `service`, `level`, `message`, `trace_id`. A request middleware sets `trace_id`.
- **Alerts:** `ApiDown` (`up == 0` for 30 s), `HighP95Latency` (> 2 s for 30 s), `JobFailureRate` (> 20% over 2 min).
  Each alert carries `service` and `category` labels so triage can use them.
- **Business logic** (ratio computation) lives in its own module; route functions stay thin.

## Tasks
### 1.1 Prompt — API and data
> Read AGENTS.md, docs/MASTER_PROMPT.md, STATUS.md and this file. In `services/demo_app` build a FastAPI
> "Financial Data API" on Postgres (`demo_app` DB) with SQLAlchemy 2 and Alembic. Endpoints:
> `GET /api/companies`, `GET /api/financials/{company_id}`, `POST /api/processing-jobs`,
> `GET /api/processing-jobs/{job_id}`, `GET /health`. Use a configurable DB connection pool
> (`DB_POOL_SIZE`, `DB_POOL_TIMEOUT`) read from env so faults can change it later.
> Seed 100 synthetic companies and 5,000 financial records with Faker (fixed seed). Tests for every endpoint.

### 1.2 Prompt — Background worker
> Add a worker process that picks up processing jobs from Postgres, computes simple ratios for a company,
> and marks jobs done/failed. Worker behavior is controlled by a config table or file so a fault can break it.
> Tests for success and failure paths.

### 1.3 Prompt — Metrics and logs
> Instrument the API and worker with Prometheus metrics: request duration histogram
> (`http_request_duration_seconds`), request count by status, DB pool in-use/size, jobs processed/failed.
> Emit structured JSON logs (service, level, message, trace_id). Add to `infra/docker-compose.yml`:
> demo app + worker containers, Prometheus (scraping them), Loki + Promtail (or Docker Loki driver) for logs,
> optional Grafana with one provisioned dashboard. Memory limits on all. Explain Prometheus and Loki to the owner briefly.

### 1.4 Prompt — Alerts and load
> Add Alertmanager and three alert rules: API down (`up == 0` for 30s), high p95 latency (> 2s for 30s),
> job failure rate (> 20% over 2m). Alertmanager posts to a webhook URL from env (IncidentPilot later).
> Add `scripts/load.py` (httpx + asyncio) that generates steady traffic with configurable concurrency.

## Tests
- Every endpoint: success, not found, invalid input.
- Worker: job succeeds, job fails on bad config, failed job is counted.
- Seed is deterministic (same counts and same first company on two runs).
- Smoke script or test: scrape `/metrics` and assert the six metric names exist.

## Risks
- **RAM:** Prometheus, Loki, Promtail, Alertmanager and Grafana add up. Make Grafana optional and set limits early.
- **Promtail on Windows:** it needs the Docker socket or container log paths. If it fails, use the Docker Loki logging driver and record the choice in DECISIONS.md.
- **Alert timing:** a 30 s `for` clause means alerts take about a minute to appear; plan Phase 2 tests around that.
- **Port clashes:** ports are fixed in `docs/ARCHITECTURE.md`. Do not change them silently.

## Success criteria (all must be true to close the phase)
- Whole stack starts with one compose command and stays under ~5 GB RAM.
- Prometheus shows the app's metrics; Loki returns the app's logs for a query.
- Stopping the API container makes the "API down" alert fire.
- Tests pass; STATUS.md updated.

## Checklist
- [ ] Read AGENTS.md, MASTER_PROMPT.md, STATUS.md; confirm Phase 0 is closed
- [ ] 1.1 API endpoints + Alembic migrations + seeded data + endpoint tests
- [ ] 1.1b DB pool size/timeout configurable from env
- [ ] 1.1c `change_events` table and write helper (feeds Phase 4 `get_recent_changes`)
- [ ] 1.2 Worker processes jobs; success and failure tests
- [ ] 1.2b `worker_config` table controls worker behaviour
- [ ] 1.3 Prometheus metrics exported with the six agreed names
- [ ] 1.3b Structured JSON logs visible in Loki
- [ ] 1.3c Compose services have memory limits; stack < ~5 GB RAM
- [ ] 1.4 Alertmanager with 3 rules and `service`/`category` labels; webhook URL from env
- [ ] 1.4b `scripts/load.py` generates configurable traffic
- [ ] Stopping the API fires `ApiDown` (verified)
- [ ] `.\tasks.ps1 check` passes; STATUS.md updated; one-line log entry added

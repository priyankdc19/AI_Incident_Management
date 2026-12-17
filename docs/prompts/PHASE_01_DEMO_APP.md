# Phase 1 — Demo financial application (System A) (3 days)

**Goal:** a small, realistic "production" app that IncidentPilot can watch and that can genuinely fail.
**ADLC/FDE concepts:** business context, observability foundations, production realism.

## 1.1 Prompt — API and data
> Read AGENTS.md, docs/MASTER_PROMPT.md, STATUS.md and this file. In `services/demo_app` build a FastAPI
> "Financial Data API" on Postgres (`demo_app` DB) with SQLAlchemy 2 and Alembic. Endpoints:
> `GET /api/companies`, `GET /api/financials/{company_id}`, `POST /api/processing-jobs`,
> `GET /api/processing-jobs/{job_id}`, `GET /health`. Use a configurable DB connection pool
> (`DB_POOL_SIZE`, `DB_POOL_TIMEOUT`) read from env so faults can change it later.
> Seed 100 synthetic companies and 5,000 financial records with Faker (fixed seed). Tests for every endpoint.

## 1.2 Prompt — Background worker
> Add a worker process that picks up processing jobs from Postgres, computes simple ratios for a company,
> and marks jobs done/failed. Worker behavior is controlled by a config table or file so a fault can break it.
> Tests for success and failure paths.

## 1.3 Prompt — Metrics and logs
> Instrument the API and worker with Prometheus metrics: request duration histogram
> (`http_request_duration_seconds`), request count by status, DB pool in-use/size, jobs processed/failed.
> Emit structured JSON logs (service, level, message, trace_id). Add to `infra/docker-compose.yml`:
> demo app + worker containers, Prometheus (scraping them), Loki + Promtail (or Docker Loki driver) for logs,
> optional Grafana with one provisioned dashboard. Memory limits on all. Explain Prometheus and Loki to the owner briefly.

## 1.4 Prompt — Alerts and load
> Add Alertmanager and three alert rules: API down (`up == 0` for 30s), high p95 latency (> 2s for 30s),
> job failure rate (> 20% over 2m). Alertmanager posts to a webhook URL from env (IncidentPilot later).
> Add `scripts/load.py` (httpx + asyncio) that generates steady traffic with configurable concurrency.

## Success criteria (all must be true to close the phase)
- Whole stack starts with one compose command and stays under ~5 GB RAM.
- Prometheus shows the app's metrics; Loki returns the app's logs for a query.
- Stopping the API container makes the "API down" alert fire.
- Tests pass; STATUS.md updated.

## Checklist
- [ ] 1.1 API endpoints + Alembic migrations + seeded data + endpoint tests
- [ ] 1.1b DB pool size/timeout configurable from env
- [ ] 1.2 Worker processes jobs; success and failure tests
- [ ] 1.3 Prometheus metrics exported (latency histogram, status counts, pool usage, job counters)
- [ ] 1.3b Structured JSON logs visible in Loki
- [ ] 1.3c Compose services have memory limits; stack < ~5 GB RAM
- [ ] 1.4 Alertmanager with 3 rules; webhook URL from env
- [ ] 1.4b `scripts/load.py` generates configurable traffic
- [ ] `.\tasks.ps1 check` passes; STATUS.md updated

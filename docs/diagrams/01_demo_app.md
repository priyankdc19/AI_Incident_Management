# Phase 1: the demo financial app (System A)

Sources: `services/demo_app/`, `infra/prometheus/alerts.yml`, decisions 23-27.

## 1. How the API handles a request

The API sheds load past 32 requests in progress, so an overload shows up as fast errors rather than a frozen
service (decision 27). Health, metrics and admin routes are never shed.

```mermaid
flowchart TD
    REQ["Incoming request"] --> KIND{"health, metrics<br/>or admin?"}
    KIND -- yes --> SERVE
    KIND -- no --> LIMIT{"requests in progress<br/>above the limit (32)?"}
    LIMIT -- yes --> SHED["503 at once<br/>(counted as an error)"]
    LIMIT -- no --> SERVE["Handle the request"]
    SERVE --> FLAGS["Read runtime config<br/>(pool size, flags, limit)"]
    FLAGS --> ROUTE{"endpoint"}
    ROUTE -- "companies, financials,<br/>transactions, transfers" --> POOL["Take a DB connection<br/>from the request pool"]
    ROUTE -- "/api/fx/quote" --> FXC{"cached-rates<br/>flag on?"}
    FXC -- yes --> CACHE["Use cached rates"]
    FXC -- no --> FX["Call FX provider stub"]
    POOL --> DB[("Postgres demo_app")]
    SERVE --> LOG["JSON access log<br/>with trace id"]
    SERVE --> MET["Prometheus metrics<br/>latency, errors, in-flight, pool"]
```

## 2. Runtime config and the admin API

The settings a remediation can change live in Postgres and are read through a separate small control pool, so they
can still be changed when the request pool is exhausted (decision 23).

```mermaid
flowchart LR
    ADMIN["Admin API<br/>(API key)"] --> CONF[("runtime config table")]
    ADMIN --> IDX["recreate index"]
    ADMIN --> TERM["terminate a blocking session"]
    CONF --> CP["control pool<br/>(own connections)"]
    CP --> APIW["API and worker<br/>read settings"]
    CONF -.-> S1["db pool size"]
    CONF -.-> S2["API concurrency limit"]
    CONF -.-> S3["feature flags"]
    CONF -.-> S4["worker concurrency and config<br/>(validated, last known good kept)"]
```

## 3. The background worker

```mermaid
flowchart TD
    Q["Job queue in Postgres"] --> SLOTS["Up to 8 slots,<br/>concurrency set at runtime"]
    SLOTS --> VALID{"worker config valid?"}
    VALID -- no --> FAIL["job fails<br/>(JobFailureRate)"]
    VALID -- yes --> RUN["settlement job"]
    RUN --> RES[("job results")]
    SCHED["Every 60 s"] --> RECON["reconciliation<br/>against a watermark"]
    RECON --> MISMATCH{"ledger rows agree?"}
    MISMATCH -- no --> ALERTR["ReconciliationMismatch"]
    SLOTS -- "concurrency 0" --> BACKLOG["queue grows<br/>(JobBacklogGrowing)"]
```

## 4. From telemetry to an alert

Alerts describe what users feel, never a cause (decision 14). Each carries `service` and `signal` labels.

```mermaid
flowchart LR
    API["demo-api"] -- "scrape /metrics" --> PROM["Prometheus"]
    WK["demo-worker"] -- "scrape /metrics" --> PROM
    API -- "JSON logs" --> ALLOY["Alloy"] --> LOKI["Loki"]
    WK -- "JSON logs" --> ALLOY
    PROM --> RULES{"alert rules"}
    RULES --> A1["ApiUnavailable<br/>signal: availability"]
    RULES --> A2["ApiHighErrorRate<br/>signal: errors"]
    RULES --> A3["ApiHighLatency<br/>signal: latency"]
    RULES --> A4["JobFailureRate<br/>signal: errors"]
    RULES --> A5["JobBacklogGrowing<br/>signal: backlog"]
    RULES --> A6["ReconciliationMismatch<br/>signal: data"]
    A1 & A2 & A3 & A4 & A5 & A6 --> AM["Alertmanager"] -- "webhook to ALERT_WEBHOOK_URL" --> IP["IncidentPilot :8000"]
```

## 5. Load used in every test and recording

`scripts/load.py` is open-loop: requests arrive on a schedule whether or not earlier ones finished, like real users
(decision 32: aiohttp, and missed arrivals after a laptop pause are skipped, not burst).

```mermaid
flowchart LR
    SEED["seed"] --> MODE{"mode"}
    MODE --> STEADY["steady"]
    MODE --> VAR["variable<br/>(campaign, about 100 req/s)"]
    MODE --> SPIKE["spike"]
    STEADY & VAR & SPIKE --> SCHED["arrival schedule"] --> SEND["aiohttp client"] --> API["demo-api"]
    SCHED -- "laptop paused?" --> SKIP["skip missed arrivals,<br/>log the count"]
```

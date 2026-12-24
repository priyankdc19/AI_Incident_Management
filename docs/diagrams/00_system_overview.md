# System overview

Sources: `docs/ARCHITECTURE.md`, `docs/SPEC.md`, `infra/docker-compose.yml`.

## 1. The two systems and every service

System A is the "production" being watched; System B is IncidentPilot, which investigates it. Every port listens on
127.0.0.1 only.

```mermaid
flowchart LR
    subgraph A["System A: demo financial app"]
        API["demo-api :8001<br/>FastAPI + admin API"]
        WORKER["demo-worker<br/>metrics :8004"]
        FX["FX provider stub :8003"]
        DEMODB[("Postgres<br/>demo_app")]
        API --> DEMODB
        WORKER --> DEMODB
        API --> FX
    end

    subgraph OBS["Observability"]
        PROM["Prometheus :9090<br/>6 symptom alerts"]
        AM["Alertmanager :9093"]
        ALLOY["Alloy"]
        LOKI["Loki :3100"]
        ALLOY --> LOKI
        PROM --> AM
    end

    subgraph FC["Fault controller :8002"]
        CTRL["inject / revert / noise<br/>/ops/restart"]
        GT[("ground_truth schema")]
        SOCK["Docker socket"]
        CTRL --> GT
        CTRL --- SOCK
    end

    subgraph B["System B: IncidentPilot AI"]
        IPAPI["IncidentPilot API :8000<br/>(Phase 5.3)"]
        GRAPH["LangGraph workflow<br/>agents"]
        MCP["MCP servers :8010<br/>metrics, logs, platform, remediation"]
        PMCP["Prometheus MCP :8011<br/>third party, read-only"]
        QD[("Qdrant :6333<br/>runbooks + history reports")]
        WF[("Postgres incidentpilot<br/>schema workflow")]
        IPAPI --> GRAPH
        GRAPH --> MCP
        GRAPH --> PMCP
        GRAPH --> QD
        GRAPH --> WF
    end

    OLLAMA["Ollama :11434<br/>embeddings, local fallback"]
    OR["OpenRouter (cloud)<br/>agent model"]

    API -- "/metrics" --> PROM
    WORKER -- "/metrics" --> PROM
    API -- "JSON logs" --> ALLOY
    WORKER -- "JSON logs" --> ALLOY
    AM -- "webhook" --> IPAPI
    CTRL -- "breaks on purpose" --> A
    MCP --> PROM
    MCP --> LOKI
    MCP --> DEMODB
    MCP -- "admin API" --> API
    MCP -- "restart only" --> CTRL
    PMCP --> PROM
    GRAPH --> OR
    GRAPH --> OLLAMA

    classDef boundary fill:#fde2e2,stroke:#c0392b,color:#000
    classDef planned fill:#eeeeee,stroke:#888,stroke-dasharray: 5 5,color:#000
    class GT,SOCK boundary
    class IPAPI planned
```

## 2. One incident, end to end

The full flow once Phases 5 and 6 are complete. The alert names a symptom, never a cause.

```mermaid
sequenceDiagram
    autonumber
    participant FC as Fault controller
    participant A as Demo app
    participant P as Prometheus + Alertmanager
    participant IP as IncidentPilot workflow
    participant T as MCP tools
    participant K as Qdrant knowledge
    participant H as Human
    FC->>A: inject a fault (cause stored in ground_truth)
    A->>P: metrics drift (latency, errors, backlog...)
    P->>IP: webhook: symptom alert, e.g. ApiHighLatency
    IP->>IP: triage: severity and signal
    IP->>T: investigate: metrics, logs, config, DB activity, changes
    T-->>IP: evidence with ids
    IP->>K: retrieve runbooks and similar past incidents
    K-->>IP: cited snippets
    IP->>IP: diagnose: cause, cited facts, ruled-out alternatives
    IP->>IP: propose one action from the catalog
    IP->>H: ask for approval (Phase 6)
    H-->>IP: approve, reject or ask for a revision
    IP->>T: execute the approved action (Phase 6)
    T->>A: admin API call or narrow restart
    IP->>T: verify with independent measurements
    IP->>IP: report, store verified resolution as memory
```

## 3. Who may read what

The rules that keep the benchmark honest and the system safe (AGENTS.md).

```mermaid
flowchart TB
    subgraph SECRET["Hidden from every runtime agent"]
        GT[("ground_truth.fault_runs<br/>true cause, expected fix")]
        LABELS["datasets/**/labels.jsonl"]
    end
    FCTRL["Fault controller"] -- "writes" --> GT
    EVAL["Evaluation runner (Phase 7)"] -- "reads" --> GT
    EVAL -- "reads" --> LABELS
    AGENTS["IncidentPilot agents"] -. "denied by Postgres grants" .-x GT
    AGENTS -. "import check test (Phase 5.3)" .-x LABELS
    AGENTS -- "only through MCP tools" --> TOOLS["metrics, logs, platform,<br/>remediation"]
    TOOLS -- "execute_action needs a valid approval token" --> ADMIN["demo admin API"]
    DOCKER["Docker socket"] --- FCTRL
    TOOLS -. "never" .-x DOCKER

    classDef boundary fill:#fde2e2,stroke:#c0392b,color:#000
    class GT,LABELS,DOCKER boundary
```

## 4. Phase roadmap

```mermaid
flowchart LR
    P0["0 Foundation"] --> P1["1 Demo app"] --> P2["2 Fault injection"] --> P3["3 Datasets"]
    P3 --> P4["4 MCP + RAG"] --> P5["5 Agents + memory"] --> P6["6 Harness + approval"]
    P6 --> P7["7 Evaluation"] --> P8["8 Dashboard + demo"] --> P9["9 Improvement agent<br/>(optional)"]

    classDef done fill:#d5f5e3,stroke:#1e8449,color:#000
    classDef active fill:#fef9e7,stroke:#b7950b,color:#000
    classDef planned fill:#eeeeee,stroke:#888,stroke-dasharray: 5 5,color:#000
    class P0,P1,P2,P3,P4 done
    class P5 active
    class P6,P7,P8,P9 planned
```

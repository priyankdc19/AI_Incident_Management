# Phase 8: React dashboard and demo (planned)

Drawn from `docs/prompts/PHASE_08_DASHBOARD_DEMO.md`. Redrawn when Phase 8 is built.

```mermaid
flowchart LR
    USER["owner / reviewer"] --> UI["React dashboard :5173"]
    UI -- "GET /incidents" --> API["IncidentPilot API :8000"]
    UI -- "incident detail: timeline,<br/>evidence, diagnosis" --> API
    UI -- "approve / reject / revise" --> API
    API --> WF["LangGraph workflow"]
    API --> DB[("Postgres: state, audit,<br/>approvals")]
    UI -. "link" .-> LF["Langfuse trace"]

    classDef planned fill:#eeeeee,stroke:#888,stroke-dasharray: 5 5,color:#000
    class UI,API,WF,DB,LF planned
```

## The live demo

```mermaid
sequenceDiagram
    participant O as Owner
    participant FC as Fault controller
    participant IP as IncidentPilot
    participant UI as Dashboard
    O->>FC: inject a fault
    FC-->>IP: alert arrives through Alertmanager
    IP->>UI: incident appears, steps stream in
    UI->>O: proposal with evidence, waiting for approval
    O->>UI: approve
    IP->>IP: execute, verify recovery
    IP->>UI: resolved, report shown
```

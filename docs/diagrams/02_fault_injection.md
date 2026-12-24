# Phase 2: fault injection

Sources: `services/fault_controller/`, `docs/FAULTS.md`, decisions 28-31.

## 1. The life of a fault run

One fault at a time. A run nobody reverts is reverted after 15 minutes, and any active run is reverted when the
controller starts.

```mermaid
stateDiagram-v2
    [*] --> Idle
    Idle --> Active: POST /faults/{type}/inject (seed)
    Active --> Active: inject again returns the same run
    Active --> Reverted: POST /faults/{run_id}/revert
    Active --> Reverted: auto-revert after 15 min
    Active --> Reverted: controller restart
    Reverted --> Idle
    note right of Active
        Recorded in ground_truth.fault_runs:
        variant, values replaced, expected cause,
        expected proposal, context
    end note
```

## 2. What an inject does

```mermaid
flowchart TD
    IN["inject(fault, seed)"] --> VAR["seed picks the variant<br/>(which flag, how slow, which index...)"]
    VAR --> CFG{"config fault?"}
    CFG -- "yes, 60% of runs" --> OWN["write one neutral change event<br/>as config-sync"]
    CFG -- "no, or the other 40%" --> DECOY
    OWN --> DECOY{"30% of runs"}
    DECOY -- yes --> DC["harmless decoy change<br/>1-5 min before"]
    DECOY -- no --> APPLY
    DC --> APPLY["apply the fault through<br/>admin API, FX stub, DB or Docker"]
    APPLY --> REC[("ground_truth.fault_runs")]
    NOISE["Noise generator, always on<br/>routine changes, harmless flag toggles,<br/>harmless warnings every 60-240 s"] -.-> SYS["demo app"]
    APPLY --> SYS

    classDef boundary fill:#fde2e2,stroke:#c0392b,color:#000
    class REC boundary
```

## 3. Twelve faults, six alerts: why the agent must investigate

Several faults share one symptom, so the alert name alone cannot give the answer (decision 14). Two faults have
"do nothing" or "hand to a person" as the right answer.

```mermaid
flowchart LR
    LAT["ApiHighLatency"] --> F3["db_connection_leak"]
    LAT --> F4["missing_index"]
    LAT --> F6["fx_provider_slow"]
    ERR["ApiHighErrorRate"] --> F2["api_concurrency_limit_too_low"]
    ERR --> F5["lock_contention<br/>(test split only)"]
    ERR --> F7["fx_provider_errors"]
    ERR --> F8["bad_feature_flag"]
    ERR --> F12["transient_spike<br/>right answer: no action"]
    UNAV["ApiUnavailable"] --> F1["api_down"]
    JF["JobFailureRate"] --> F9["worker_bad_config"]
    JB["JobBacklogGrowing"] --> F10["worker_paused"]
    REC["ReconciliationMismatch"] --> F11["bad_input_batch<br/>right answer: escalate"]
```

## 4. The inject-fix-recover check

Every label is backed by an experiment instead of expert opinion (decision 31). `.\tasks.ps1 fault-check`, about
2 hours under load.

```mermaid
flowchart TD
    START["for each of the 12 faults"] --> INJ["inject, wait for the expected alert<br/>(up to 10 min)"]
    INJ --> FIX["apply the expected fix,<br/>exactly as IncidentPilot would"]
    FIX --> CLEAR{"every alert clears<br/>within 7 min?"}
    CLEAR -- no --> FAILC["fail: label is wrong,<br/>change or merge the fault"]
    CLEAR -- yes --> INJ2["inject again"]
    INJ2 --> WRONG["apply the tempting wrong fix"]
    WRONG --> STILL{"symptom still firing?"}
    STILL -- no --> FAILC
    STILL -- yes --> PASS["pass"]
    FAILC -. "retried once" .-> START
```

## 5. Database roles

Least privilege is enforced by Postgres itself, and checked by tests.

```mermaid
flowchart LR
    subgraph IPDB["database incidentpilot"]
        GT[("schema ground_truth")]
        WF[("schema workflow<br/>(Phase 5)")]
    end
    subgraph DEMO["database demo_app"]
        CE[("change_events")]
        ACT[("session activity")]
        ACC[("accounts")]
    end
    FCR["fault_controller role"] -- "owns, writes" --> GT
    EVR["eval_runner role"] -- "read only" --> GT
    IPR["incidentpilot_app role"] -. "denied" .-x GT
    IPR -- "owns" --> WF
    IPR -- "read" --> CE
    IPR -- "read" --> ACT
    REP["reporting role<br/>(acts like another client)"] -- "read, lock rows" --> ACC

    classDef boundary fill:#fde2e2,stroke:#c0392b,color:#000
    class GT boundary
```

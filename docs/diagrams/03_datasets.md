# Phase 3: fault campaign and datasets

Sources: `datasets/` (`incident_datasets`), `docs/DATASETS.md`, decisions 33-40.

## 1. One campaign run

The campaign recorded 234 accepted runs, one after another, with the variable load running the whole time
(decision 36).

```mermaid
flowchart TD
    ROW["next row of the seeded plan<br/>(fault, seed, noise seed, split)"] --> HEALTHY{"stack healthy?<br/>no alert, no fault"}
    HEALTHY -- "wait, up to 10 min" --> HEALTHY
    HEALTHY -- yes --> QUIET["restart noise with the row's seed,<br/>stay healthy for 5 min (quiet period)"]
    QUIET --> INJECT["inject the row's fault"]
    INJECT --> WAIT{"first webhook<br/>within 10 min?"}
    WAIT -- no --> DISCARD["discard: no_alert"]
    WAIT -- yes --> EXPECTED{"one of the fault's<br/>expected alerts?"}
    EXPECTED -- no --> DISCARD2["discard: unexpected_alert"]
    EXPECTED -- yes --> OBS["observed_at = webhook + 60 s"]
    OBS --> RECORD["record the bundle as of observed_at"]
    RECORD --> REVERT["revert, wait for every alert to clear"]
    REVERT --> QUALITY{"quality rules pass?<br/>(no data gap, complete, recovered)"}
    QUALITY -- no --> DISCARD3["discard with reason"]
    QUALITY -- yes --> ACCEPT["accepted: bundle + label<br/>(label from the fault controller)"]
    DISCARD & DISCARD2 & DISCARD3 & ACCEPT --> LOG["campaign.jsonl"]
    LOG --> ROW
```

## 2. What a replay bundle holds

A bundle is everything IncidentPilot's tools could have seen at `observed_at`. The label is stored separately.

```mermaid
flowchart LR
    B["bundle/<id>/"] --> AL["alert.json<br/>webhook as received"]
    B --> AS["alerts_state.json<br/>pending and firing alerts"]
    B --> MET["metrics.json<br/>named query set, 30 min, 15 s step"]
    B --> LOGS["logs.jsonl.gz<br/>every API and worker line, 30 min"]
    B --> CH["changes.json<br/>change events, 2 h"]
    B --> DBA["DB activity samples, every 10 s"]
    B --> CFG["config, indexes"]
    LAB["labels.jsonl (separate)<br/>root cause, expected proposal"]

    classDef boundary fill:#fde2e2,stroke:#c0392b,color:#000
    class LAB boundary
```

## 3. The splits and who may use each

Splits are made by seed group, so near-identical runs never land on both sides (decision 33). `lock_contention`
appears only in test, to measure a fault the agent has never seen.

```mermaid
flowchart LR
    ALL["234 accepted runs"] --> H["history 77"]
    ALL --> D["dev 55"]
    ALL --> V["validation 44"]
    ALL --> T["test 58<br/>frozen, SHA-256 checksums"]
    H --> RAG["history reports<br/>indexed in Qdrant"]
    H --> BASE["baselines fitted here"]
    D --> TUNE["build and tune prompts,<br/>score baselines"]
    V --> CMP["compare prompt versions,<br/>tune thresholds"]
    T --> ONCE["evaluated once,<br/>after tuning on validation"]

    classDef boundary fill:#fde2e2,stroke:#c0392b,color:#000
    class T,ONCE boundary
```

## 4. Writing a history report

History reports are the "past incidents" the agent can search. The model never sees the raw bundle, and code
rejects any report that invents numbers (decision 40).

```mermaid
flowchart TD
    BUNDLE["history bundle"] --> DIGEST["evidence digest built in code<br/>alert, changes, config, indexes,<br/>metrics vs the quiet period,<br/>top log messages, DB sessions"]
    LABEL["label: cause and fix"] --> PROMPT
    DIGEST --> PROMPT["prompt history-report-v2"]
    PROMPT --> MODEL["Mistral 5 Flash<br/>reasoning medium"]
    MODEL --> CHECK{"code checks:<br/>numbers and quotes in the digest?<br/>no 'staged' words?<br/>no recording ids?"}
    CHECK -- pass --> SAVE["history report"]
    CHECK -- "fail, first time" --> RETRY["send back once<br/>with the problems listed"] --> MODEL
    CHECK -- "fail again" --> REJECT["rejected"]
```

Result: 77 of 77 written, 72 on the first draft, $0.11 in total.

## 5. How the report model was chosen

```mermaid
flowchart LR
    PILOT["10 pilot runs"] --> GEN["each candidate model<br/>writes 10 reports"]
    GEN --> CODE["code checks:<br/>accepted, first try,<br/>cost, time"]
    GEN --> BLIND["blind grader (Claude Sonnet)<br/>faithful, reasoning, useful, 1-5"]
    CODE & BLIND --> PICK["Mistral 5 Flash medium:<br/>10/10 first try, $0.0012,<br/>most faithful (4.2)"]
    PICK --> V2["grader notes led to prompt v2,<br/>re-piloted 10/10"]
```

Full tables: `datasets/reports/history_generator_comparison.md`.

## 6. Validation and release

```mermaid
flowchart LR
    BUNDLES["bundles + labels"] --> VAL["validators: schemas, splits,<br/>held-out fault, catalog, leakage,<br/>history reports"]
    VAL --> QR["quality_report.md<br/>baselines with intervals"]
    VAL --> FREEZE["test split frozen<br/>test_sha256.txt"]
    VAL --> PKG["reproducible zips<br/>(sorted, fixed timestamps)"]
    PKG --> MAN["release_sha256.txt"]
    PKG --> GH["GitHub release dataset-v1"]
    GH -- "download" --> VERIFY["package --verify<br/>checks every digest"]
```

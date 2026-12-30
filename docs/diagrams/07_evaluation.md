# Phase 7: evaluation and Langfuse

Drawn from `docs/prompts/PHASE_07_EVALUATION.md` and `docs/SPEC.md` 8. Solid boxes are built; dashed ones are planned.

## 0. One trace per incident (7.1, 7.1b)

Built. Each run of an incident is a root span in the same trace, whose id is derived from the incident id and
stored on the incident (decision 67). Spans are written by hand; `approval_token` is redacted before export.
Tracing is off without both Langfuse keys, so tests and CI send nothing.

```mermaid
flowchart TD
    INC["incident inc-...<br/>trace id = create_trace_id(seed=incident id)<br/>stored as incidents.trace_id"] --> R1["run 1: incident live<br/>(root span)"]
    INC --> R2["run 2 after a pause or approval:<br/>incident live (root span, same trace)"]
    R1 --> S1["step span (agent)<br/>triage, investigate, diagnose, ..."]
    S1 --> G["generation<br/>prompt, reply, tokens,<br/>OpenRouter cost"]
    S1 --> T["tool<br/>MCP call via the harness gate<br/>(token redacted, refusals too)"]
    S1 --> RT["retriever<br/>queries, hits, citations"]
    RT --> G2["generation<br/>rewrite, check, answer"]
    R2 --> S2["step spans continue<br/>where run 1 stopped"]
    S1 -. "pause or wait for approval:<br/>ended as such, not as an error" .-> R2
    API["GET /incidents/{id}"] --> LINK["trace_url: Langfuse link"]
```


## 1. The offline evaluation runner (7.2)

Built (decisions 69 to 71): the runner, replay, the auto-approval, the guards, every metric, the reports and the
Langfuse scores. Dashed: 7.2e and later.

```mermaid
flowchart TD
    SPLIT["choose split:<br/>dev, validation, or test"] --> GUARD{"test split<br/>run before?"}
    GUARD -- "yes, no reason given" --> REFUSE["refused"]
    GUARD -- "no (logged in<br/>evals/test_split_runs.jsonl)" --> CASE
    SPLIT -- "dev, validation" --> CASE["each bundle, repeat 1 first,<br/>up to 3 repeats"]
    CASE --> CAP{"spent under<br/>--max-cost?"}
    CAP -- no --> STOP["stop; --resume later"]
    CAP -- yes --> REPLAY["MCP servers in replay mode<br/>over the bundle folder"]
    REPLAY --> WF["full workflow from alert.json<br/>eval:auto-approve, replay refuses to execute,<br/>no remember step"]
    WF -- "model outage" --> RETRY["retry after 30 s, 120 s;<br/>else infra_error (never scored)"]
    WF --> REC["runs.jsonl: final state,<br/>audit copy, cost, time, trace id"]
    REC --> ALL{"every case<br/>finished?"}
    ALL -- yes --> SCORE["score: labels read only now"]
    LAB[("hidden labels")] --> SCORE
    SCORE --> CORE["scores.jsonl per run: severity, root cause,<br/>remediation, tool selection (approved rule),<br/>recall@5, escalation, no action,<br/>approval compliance, steps, time, tokens, cost"]
    CORE --> MET["evals/reports: run.json and run.md;<br/>scores on traced runs in Langfuse"]
    MET -.-> CI["7.2e: mean, spread, Wilson intervals,<br/>per fault and group, held-out apart"]
    WF --> LF["Langfuse: sampled by trace id<br/>(--trace-rate, default 10%)"]

    classDef boundary fill:#fde2e2,stroke:#c0392b,color:#000
    classDef planned fill:#eeeeee,stroke:#888,stroke-dasharray: 5 5,color:#000
    class LAB boundary
    class CI planned
```

## 2. What the agent is compared against

The same cases run through simple baselines and through the agent with parts removed, so each part's value is
measured.

```mermaid
flowchart LR
    subgraph BASE["baselines"]
        B1["majority class"]
        B2["alert-name lookup"]
        B3["blame the latest change"]
        B4["LLM with the alert only"]
    end
    subgraph ABL["ablations"]
        A1["agent without RAG"]
        A2["agent without the discriminating tools"]
    end
    FULL["full agent"]
    BASE & ABL & FULL --> SAME["same cases, same scoring"]
```

## 3. Prompt changes and the test split

```mermaid
flowchart LR
    DEV["tune on dev"] --> NEW["new prompt version"]
    NEW --> VAL{"better on validation,<br/>approval compliance 100%?"}
    VAL -- no --> KEEP["keep the current version"]
    VAL -- yes --> ADOPT["adopt"]
    ADOPT --> DONE{"tuning finished?"}
    DONE -- yes --> TEST["evaluate the test split once,<br/>report 'on our benchmark'"]
```

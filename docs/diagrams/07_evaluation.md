# Phase 7: evaluation and Langfuse (planned)

Drawn from `docs/prompts/PHASE_07_EVALUATION.md` and `docs/SPEC.md` 8. Redrawn when Phase 7 is built.

## 1. The offline evaluation runner

```mermaid
flowchart TD
    SPLIT["choose split:<br/>dev, validation, or test (once)"] --> CASE["for each bundle, 3 runs"]
    CASE --> REPLAY["MCP servers in replay mode<br/>on this bundle"]
    REPLAY --> WF["run the full workflow<br/>long-term memory writes OFF"]
    WF --> OUT["diagnosis, proposal, steps,<br/>tokens, cost, trace"]
    LAB[("hidden label")] --> SCORE
    OUT --> SCORE["score inside the runner"]
    SCORE --> MET["root cause, severity, remediation,<br/>tool selection, recall@5, escalation and<br/>no-action correctness, approval compliance,<br/>evidence grounding, latency, cost"]
    MET --> CI["mean, spread, 95% Wilson intervals<br/>per fault and per group;<br/>held-out fault reported separately"]
    WF --> LF["Langfuse: one trace per incident"]

    classDef boundary fill:#fde2e2,stroke:#c0392b,color:#000
    classDef planned fill:#eeeeee,stroke:#888,stroke-dasharray: 5 5,color:#000
    class LAB boundary
    class SPLIT,CASE,REPLAY,WF,OUT,SCORE,MET,CI,LF planned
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

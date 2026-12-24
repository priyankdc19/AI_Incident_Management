# Phase 5: LangGraph agents and memory

Sources: `services/incidentpilot/src/incidentpilot/llm.py`, `.../workflow/`, decisions 13, 43, 46, 47.
Status: built (5.0-5.3).

## 1. The incident workflow graph (built, 5.1)

Plain Python decides every route from the state; the model only fills in facts such as "is there enough
evidence?" and "how sure am I?" (decision 47).

```mermaid
flowchart TD
    S(["alert webhook"]) --> TRI["triage<br/>severity, signal"]
    TRI --> INV["investigate<br/>MCP tools"]
    INV --> RK["retrieve_knowledge<br/>agentic RAG"]
    RK --> DIA["diagnose<br/>cause, cited facts, ruled out"]
    DIA -- "not enough evidence,<br/>at most 2 extra rounds" --> INV
    DIA -- "confidence below 0.6" --> ESC["escalate<br/>hand to a person<br/>(records escalate_to_human<br/>if no proposal yet)"]
    DIA -- "confident" --> PRO["propose_remediation<br/>one catalog action"]
    PRO -- "change action" --> APP["approval<br/>(placeholder until Phase 6)"]
    PRO -- "no_action_monitor" --> VER
    PRO -- "escalate_to_human" --> ESC
    APP --> VER["verify<br/>independent measurements"]
    VER --> REP["report"]
    ESC --> REP
    REP --> E(["resolved / closed_no_action / escalated"])
    TRI -. "any agent gave up<br/>(e.g. parse failed twice)" .-> ESC
    INV & RK -.-> ESC

    classDef planned fill:#eeeeee,stroke:#888,stroke-dasharray: 5 5,color:#000
    classDef boundary fill:#fde2e2,stroke:#c0392b,color:#000
    class APP boundary
```

## 2. How the outcome is decided (built, 5.1)

```mermaid
flowchart LR
    V{"verification:<br/>symptom recovered?"} -- no --> X["escalated"]
    V -- yes --> K{"proposal kind"}
    K -- "change" --> R["resolved"]
    K -- "monitor (no action)" --> C["closed_no_action"]
```

## 3. The incident state (built, 5.1)

One typed object, saved after every step. Evidence and timeline grow through reducers; every other field is
replaced by the step that sets it.

```mermaid
classDiagram
    class IncidentState {
        incident_id
        source: live or replay
        alert: Alert
        triage: Triage
        evidence: list of Evidence (added to)
        investigation_rounds
        knowledge: Knowledge
        diagnosis: Diagnosis
        proposal: RemediationProposal
        approval_status
        verification: Verification
        escalation_reason
        outcome
        timeline: list of TimelineEvent (added to)
        llm_calls: model, tokens, cost per call (added to)
    }
    class Evidence {
        id
        tool
        summary (one line)
        data
    }
    class Diagnosis {
        root_cause
        confidence 0..1
        confirmed_facts: at least 1, each cites evidence
        hypotheses
        ruled_out: at least 1, each cites evidence
        citations
        enough_evidence
        next_checks
    }
    class RemediationProposal {
        action: must be in the catalog
        params: checked against the catalog
        risk
        expected_effect
        version
    }
    IncidentState --> Evidence
    IncidentState --> Diagnosis
    IncidentState --> RemediationProposal
    IncidentState --> Verification
    IncidentState --> Knowledge
```

## 4. Checkpoints and resume (built, 5.1)

LangGraph saves the state to Postgres after every step, so a run that crashes continues where it stopped
(tested on the real database).

```mermaid
sequenceDiagram
    participant W1 as Workflow, first process
    participant DB as Postgres schema workflow
    participant W2 as Workflow, new process
    W1->>DB: after triage: save state
    W1->>DB: after investigate: save state
    W1->>DB: after retrieve_knowledge: save state
    W1--xW1: crash during diagnose
    W2->>DB: load the latest state for this incident
    DB-->>W2: state after retrieve_knowledge
    W2->>W2: run diagnose, propose, approval, verify, report
    W2->>DB: save after each step
    Note over DB: only our own state classes may be rebuilt from a checkpoint
```

## 5. Model access (built, 5.0)

```mermaid
flowchart LR
    AG["agents"] --> CM["chat_model()"]
    KB["knowledge search (Phase 4)"] --> LC["LLMClient<br/>text in, text + cost out"]
    LC --> CM
    CM --> OAI["ChatOpenAI adapter"] --> OR["OpenRouter<br/>openai/gpt-6-luna"]
    CM -- "local=True" --> OLL["ChatOllama adapter"] --> Q["qwen3:4b on the laptop"]
    LC --> EMB["OllamaEmbeddings"] --> QE["qwen3-embedding:0.6b"]
    NOTE["adapter retries off:<br/>the Phase 6 harness owns retries"] -.-> CM
```

## 6. What each agent sees (built, 5.2)

Each step gets a context built for it, not the whole state. The fixed part of each prompt comes first and is
identical across calls so the provider can cache it; the changing part comes last (decision 43). Everything that
does not come from our own code is fenced as untrusted data (decision 35).

```mermaid
flowchart LR
    subgraph PROMPT["one agent call"]
        FIXED["fixed part (cached)<br/>prompts/agent/v1.md,<br/>shared untrusted-data rule,<br/>output JSON schema<br/>(remediation: action catalog)"]
        CHANGING["changing part<br/>alert, evidence ids with<br/>one-line summaries,<br/>knowledge snippets,<br/>all inside untrusted blocks"]
        FIXED --> CHANGING
    end
    CHANGING --> MODEL["agent model<br/>(JSON mode)"] --> PARSE{"valid JSON for the<br/>Pydantic model, and<br/>code checks pass?"}
    PARSE -- yes --> STATE["update the state"]
    PARSE -- "no, first time:<br/>problems sent back" --> MODEL
    PARSE -- "no, again" --> ESC["escalation_reason set"]
```

Code checks: the diagnosis may cite only evidence ids and knowledge citations that exist; the proposal must be a
catalog action with valid parameters.

| Agent | Model? | Tools (allowlist) | Sees |
|---|---|---|---|
| triage | yes | none | the alert |
| investigation | yes, tool-calling loop | metrics, logs, platform | alert, triage, earlier evidence summaries, checks the diagnosis asked for |
| knowledge | yes (Phase 4 retriever) | Qdrant | alert and evidence summaries |
| diagnosis | yes | none | alert, evidence summaries, knowledge snippets, rounds left |
| remediation | yes | `list_actions` (read once into the fixed part) | alert, evidence summaries, diagnosis, runbook steps |
| verification | live only | metrics | alert, proposal, fresh measurements |
| report | no, written in code | none | the whole state |

## 7. The investigation loop (built, 5.2)

The model chooses the tools; code bounds the loop and records every result as evidence.

```mermaid
sequenceDiagram
    participant C as Investigation code
    participant M as Agent model
    participant T as MCP tools (live or replay)
    C->>M: fixed prompt + tool list, then alert and earlier evidence
    loop at most 8 turns, 10 tool calls
        M->>C: call tools, e.g. get_endpoint_breakdown
        alt tool on the allowlist and under the limit
            C->>T: call_tool
            T-->>C: result
            C->>M: "evidence id ev-2" + result fenced as untrusted
        else not allowed or limit used
            C->>M: "refused"
        end
    end
    M->>C: finish_investigation: one-line summary per evidence id
    Note over C: later steps see only ids and summaries
```

## 8. From an alert to an incident: the API (built, 5.3)

```mermaid
sequenceDiagram
    participant AM as Alertmanager
    participant API as IncidentPilot API :8000
    participant DB as Postgres workflow schema
    participant W as Background worker (one at a time)
    participant G as LangGraph workflow (live)
    AM->>API: POST /alerts (webhook)
    loop each alert in the payload
        alt resolved, or this firing episode already has an incident
            API-->>AM: ignored
        else new firing episode
            API->>DB: insert into incidents (status queued)
            API->>W: queue the incident
        end
    end
    API-->>AM: 202 created ids
    W->>DB: status running
    W->>G: run with live MCP tools
    G->>DB: checkpoint after every step
    W->>DB: status done or failed, outcome
    Note over API,DB: GET /incidents lists the index, GET /incidents/{id} reads the latest checkpoint
```

## 9. Long-term memory (built, 5.3)

A code step after the report. It stores a resolution only when every condition holds, so evaluation and
replay runs can never write memory. Approvals arrive in Phase 6, so nothing is stored before then.

```mermaid
flowchart TD
    REP["report"] --> REM{"remember"}
    REM -- "writes switched off<br/>(always for evaluation)" --> NO["not stored"]
    REM -- "replay incident" --> NO
    REM -- "outcome not resolved" --> NO
    REM -- "not approved" --> NO
    REM -- "recovery not observed" --> NO
    REM -- "all conditions met" --> PG[("Postgres<br/>workflow.resolutions")]
    REM -- "all conditions met" --> QD[("Qdrant chunk<br/>verified_resolution, split live")]
    QD --> LATER["later investigations find it<br/>next to history reports"]
    PG --> REBUILD["an index rebuild re-adds it<br/>from Postgres"]

    classDef boundary fill:#fde2e2,stroke:#c0392b,color:#000
    class REM boundary
```

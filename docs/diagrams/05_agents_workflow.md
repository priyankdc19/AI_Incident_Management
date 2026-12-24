# Phase 5: LangGraph agents and memory

Sources: `services/incidentpilot/src/incidentpilot/llm.py`, `.../workflow/`, decisions 13, 43, 46, 47.
Status: 5.0 and 5.1 built; agents (5.2) and the API and long-term memory (5.3) planned.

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
    DIA -- "confidence below 0.6" --> ESC["escalate<br/>hand to a person"]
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
    AG["agents (5.2)"] --> CM["chat_model()"]
    KB["knowledge search (Phase 4)"] --> LC["LLMClient<br/>text in, text + cost out"]
    LC --> CM
    CM --> OAI["ChatOpenAI adapter"] --> OR["OpenRouter<br/>openai/gpt-6-luna"]
    CM -- "local=True" --> OLL["ChatOllama adapter"] --> Q["qwen3:4b on the laptop"]
    LC --> EMB["OllamaEmbeddings"] --> QE["qwen3-embedding:0.6b"]
    NOTE["adapter retries off:<br/>the Phase 6 harness owns retries"] -.-> CM
```

## 6. What each agent sees (planned, 5.2)

Each step gets a context built for it, not the whole state. The fixed part of each prompt comes first and is
identical across calls so the provider can cache it; the changing part comes last (decision 43).

```mermaid
flowchart LR
    subgraph PROMPT["one agent call"]
        FIXED["fixed part (cached)<br/>versioned prompt prompts/agent/vN.md,<br/>tool descriptions, output schema"]
        CHANGING["changing part<br/>alert, evidence ids with<br/>one-line summaries,<br/>untrusted text fenced"]
        FIXED --> CHANGING
    end
    CHANGING --> MODEL["agent model"] --> PARSE{"output parses<br/>into the Pydantic model?"}
    PARSE -- yes --> STATE["update the state"]
    PARSE -- "no, first time" --> RETRY["retry once"] --> MODEL
    PARSE -- "no, again" --> ESC["escalation_reason set"]

    classDef planned fill:#eeeeee,stroke:#888,stroke-dasharray: 5 5,color:#000
    class FIXED,CHANGING,MODEL,PARSE,STATE,RETRY,ESC planned
```

Tool allowlists (enforced in Phase 6): triage none; investigation metrics, logs, platform; knowledge Qdrant only;
diagnosis none; remediation `list_actions`; verification metrics, logs, platform.

## 7. Long-term memory and the API (planned, 5.3)

```mermaid
flowchart LR
    AM["Alertmanager"] -- "POST /alerts" --> API["IncidentPilot API :8000"]
    API --> RUN["start the workflow"]
    UI["dashboard / curl"] -- "GET /incidents, /incidents/{id}" --> API
    RUN --> DONE{"resolved, approved<br/>and verified?"}
    DONE -- yes --> FLAG{"long-term writes enabled?<br/>(off for every evaluation run)"}
    FLAG -- yes --> PG[("Postgres: resolution")]
    FLAG -- yes --> QD[("Qdrant: summary as<br/>verified_resolution")]
    DONE -- no --> SKIP["not stored"]

    classDef planned fill:#eeeeee,stroke:#888,stroke-dasharray: 5 5,color:#000
    class API,RUN,DONE,FLAG,PG,QD,SKIP planned
```

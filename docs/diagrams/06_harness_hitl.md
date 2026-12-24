# Phase 6: harness and human-in-the-loop (planned)

Drawn from `docs/prompts/PHASE_06_HARNESS_HITL.md` and `docs/SPEC.md` 5.5 and 7. Redrawn when Phase 6 is built.

## 1. The harness around every tool call

```mermaid
flowchart TD
    CALL["agent asks for a tool call"] --> ALLOW{"tool on this agent's<br/>allowlist?"}
    ALLOW -- no --> REFUSE["refused, audited"]
    ALLOW -- yes --> STEPS{"under 15 steps and the<br/>token / cost budget?"}
    STEPS -- no --> STOP["end safely or escalate"]
    STEPS -- yes --> SCHEMA{"arguments match<br/>the tool schema?"}
    SCHEMA -- no --> REFUSE
    SCHEMA -- yes --> RUN["call the MCP tool<br/>10 s timeout"]
    RUN --> ERR{"transient error?"}
    ERR -- "yes, up to 2 retries" --> RUN
    ERR -- no --> CAP["cap the result size<br/>before any model sees it (decision 42)"]
    CAP --> FLAG["flag instruction-like text<br/>(shown in audit and approval, never blocking)"]
    FLAG --> AUDIT[("append-only audit log")]
    AUDIT --> BACK["result back to the agent"]

    classDef planned fill:#eeeeee,stroke:#888,stroke-dasharray: 5 5,color:#000
    class CALL,ALLOW,REFUSE,STEPS,STOP,SCHEMA,RUN,ERR,CAP,FLAG,AUDIT,BACK planned
```

## 2. Approval states

An approval is bound to the incident id, action, parameters and proposal version. It expires (default 15 minutes)
and can be used once.

```mermaid
stateDiagram-v2
    [*] --> pending: proposal needs a change action
    pending --> approved: person approves
    pending --> rejected: person rejects
    pending --> revision_requested: person asks for changes
    revision_requested --> pending: new proposal version
    pending --> expired: 15 minutes pass
    approved --> consumed: execute uses the token once
    approved --> expired: not used in time
    consumed --> [*]
    rejected --> [*]
    expired --> [*]
    note right of approved
        changing the proposal
        invalidates the approval
    end note
```

## 3. Approve, execute, verify

```mermaid
sequenceDiagram
    participant G as Workflow
    participant H as Human
    participant HR as Harness
    participant R as Remediation MCP
    participant A as Demo admin API
    G->>G: interrupt: pause at approval
    G-->>H: proposal, evidence, flagged text
    H->>G: approve (bound token)
    G->>HR: execute_action(proposal, token)
    HR->>R: allowlisted for the execution step only
    R->>R: verify the token itself
    R->>A: catalog action, or the narrow restart endpoint
    A-->>R: done
    R-->>G: result, token consumed
    G->>G: verify with independent queries
```

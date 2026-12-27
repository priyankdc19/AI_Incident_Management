# Phase 6: harness and human-in-the-loop (in progress)

Drawn from `docs/prompts/PHASE_06_HARNESS_HITL.md` and `docs/SPEC.md` 5.5 and 7. Built so far: per-step tool allowlists (6.1), step and budget limits, timeouts, retries and the result cap (6.1b), argument and answer checks against the tool schemas (6.1c), the append-only audit log (6.1d), the injection flag (6.1e), in `incidentpilot.harness`; the approval interrupt and the execute step (6.2); approval records bound to the proposal, with expiry (6.2b); dashed boxes are planned.

## 1. The harness around every tool call

```mermaid
flowchart TD
    CALL["agent asks for a tool call"] --> ALLOW{"tool on this agent's<br/>allowlist?"}
    ALLOW -- no --> REFUSE["refused"]
    ALLOW -- yes --> STEPS{"under 15 workflow steps and the<br/>token / cost budget?<br/>(checked before each agent step)"}
    STEPS -- no --> STOP["hand to a person with the reason<br/>(from 6.4: pause and ask, decision 51)"]
    STEPS -- yes --> SCHEMA{"arguments match the tool's<br/>input schema, none unknown?"}
    SCHEMA -- no --> REFUSE
    SCHEMA -- yes --> CHANGE{"a change<br/>(execute_action)?"}
    CHANGE -- yes --> REQ[("audit: requested,<br/>written before the call")]
    REQ --> RUN
    CHANGE -- no --> RUN["call the MCP tool<br/>10 s on the server, 12 s client wait"]
    RUN --> ERR{"transient error?"}
    ERR -- "yes, up to 2 retries" --> RUN
    ERR -- "tool server still unreachable<br/>after 2 retries" --> UNAV[("audit: unavailable")]
    UNAV --> STOP
    ERR -- "data source still down<br/>after 2 retries" --> FAILED
    ERR -- no --> OUT{"answer matches the tool's<br/>output schema?<br/>(server and MCP client check)"}
    OUT -- no --> FAILED["failed result"]
    OUT -- yes --> CAP["cap the result size<br/>before any model sees it (decision 42)"]
    CAP --> FLAG["flag instruction-like text<br/>(on the evidence, the timeline and the audit row;<br/>data unchanged, never blocking)"]
    FLAG --> AUDIT[("append-only audit log, schema audit:<br/>who, tool, args, outcome, attempts, result, time")]
    FAILED --> AUDIT
    REFUSE --> AUDIT
    AUDIT --> BACK["result back to the agent"]

```

## 2. The approval step in the workflow (6.2)

The run stops at `approval` with a LangGraph interrupt: the state is saved in the Postgres checkpoint and the
incident shows `awaiting_approval`. A decision resumes it from that step, in the same or a new process.

```mermaid
flowchart TD
    PROP["propose_remediation<br/>(version counted in code)"] --> KIND{"proposal kind"}
    KIND -- "escalate_to_human" --> ESC["escalate: hand to a person"]
    KIND -- "no_action_monitor" --> VER["verify"]
    KIND -- "change action" --> APP["approval: interrupt<br/>shows proposal, diagnosis, flagged evidence"]
    APP --> REC[("approval record apr-incident-vN<br/>pending, expires in 15 min")]
    REC --> WAIT[("checkpoint saved<br/>status awaiting_approval")]
    WAIT -- "person resumes with a decision<br/>naming the approval id" --> DEC{"decision<br/>(audited: who, action, params, version)"}
    APP -. "replay with the eval flag only:<br/>eval:auto-approve, audited" .-> DEC
    DEC -- "too late" --> ESC
    DEC -- "for another approval id" --> ESC
    DEC -- approve --> CHK{"record still approved, unexpired,<br/>bound to this incident, action,<br/>params and version?"}
    CHK -- no --> ESC
    CHK -- yes --> EXE["execute: execute_action through the harness<br/>(execution step only; nothing sent in replay)"]
    DEC -- reject --> ESC
    DEC -- "request_revision + comment" --> PROP
    EXE -- "refused or failed" --> ESC
    EXE -- done --> VER
    VER --> REP["report"]
    ESC --> REP
```

## 3. Approval states

An approval is bound to the incident id, action, parameters and proposal version. It expires (default 15 minutes)
and can be used once. Built in 6.2b: `pending`, `approved`, `rejected`, `revision_requested`, `expired`, in the
`approvals` table; `consumed` arrives with the token in 6.2c.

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

## 4. Approve, execute, verify

The interrupt, the decision and the execute step are built (6.2); the signed token and the server's own check
arrive in 6.2c, and until then the remediation server refuses every action.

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

## 5. Pause and resume (planned, 6.4)

An incident that stops for any reason pauses with its progress saved, and later continues from its last saved
step. Automatic rules handle temporary problems; a person decides when a limit is reached (decision 51).

```mermaid
flowchart TD
    RUN["incident running<br/>(checkpoint after every step,<br/>every investigation turn)"] --> STOP{"why did it stop?"}
    STOP -- "model down, rate limit,<br/>daily budget used up" --> AUTO["paused: retry later<br/>1, 5, 15, then every 30 min"]
    STOP -- "tool server down<br/>(after 2 retries)" --> WAITT["paused: until the<br/>server answers"]
    STOP -- "step limit or<br/>incident budget reached" --> ASK["paused: ask a person"]
    STOP -- "proposal needs approval" --> APPR["paused: LangGraph interrupt"]
    STOP -- "person pressed pause" --> MAN["paused: until resume"]
    STOP -- "crash or shutdown" --> CRASH["queued or running<br/>in the incidents table"]
    AUTO --> RES["resume from the last<br/>saved step"]
    WAITT --> RES
    ASK -- "continue with more" --> RES
    ASK -- "hand over" --> ESC["escalated"]
    APPR -- "approve, reject,<br/>request revision" --> RES
    MAN -- "resume" --> RES
    CRASH -- "API starts again" --> RES
    RES --> STALE{"stopped a long time?"}
    STALE -- yes --> NOTE["timeline note with the gap;<br/>diagnosis told the evidence age"]
    STALE -- no --> RUN
    NOTE --> RUN

    classDef planned fill:#eeeeee,stroke:#888,stroke-dasharray: 5 5,color:#000
    class AUTO,WAITT,ASK,APPR,MAN,CRASH,RES,STALE,NOTE planned
```

Every pause and resume is written to the audit log; a paused incident never continues silently.

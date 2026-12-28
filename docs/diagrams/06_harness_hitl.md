# Phase 6: harness and human-in-the-loop (in progress)

Drawn from `docs/prompts/PHASE_06_HARNESS_HITL.md` and `docs/SPEC.md` 5.5 and 7. Built so far: per-step tool allowlists (6.1), step and budget limits, timeouts, retries and the result cap (6.1b), argument and answer checks against the tool schemas (6.1c), the append-only audit log (6.1d), the injection flag (6.1e), in `incidentpilot.harness`; the approval interrupt and the execute step (6.2); approval records bound to the proposal, with expiry (6.2b); signed tokens checked by the remediation server, run at most once (6.2c); dashed boxes are planned.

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
and can be used once. Built: `pending`, `approved`, `rejected`, `revision_requested`, `expired` (6.2b) and `consumed` (6.2c), in the
`approvals` table.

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

Built (6.2 to 6.2c; the wait before verifying added in the live runs). The token is HMAC-SHA256 over the bound fields with `APPROVAL_SIGNING_KEY`; the audit log
stores it as `<redacted>`.

```mermaid
sequenceDiagram
    participant H as Person
    participant API as IncidentPilot API
    participant G as Workflow
    participant HR as Harness
    participant R as Remediation MCP
    participant L as executions ledger
    participant A as Demo admin API / restart endpoint
    G->>G: approval: open record, interrupt (awaiting_approval)
    H->>API: GET /approvals/pending
    API-->>H: proposal, diagnosis, flagged evidence, expiry
    H->>API: POST /approvals/{id} approve
    API->>G: resume with the decision (once)
    G->>G: record approved and audited
    G->>G: execute: record still approved, unexpired, bound?
    G->>HR: execute_action(action, params, signed token)
    HR->>R: allowlisted for the execution step only (token redacted in audit)
    R->>R: verify signature, expiry, same action and params
    R->>L: claim the approval id
    alt first use
        R->>A: catalog action (admin API) or restart (narrow endpoint)
        A-->>R: answer
        R->>L: store the result
    else used before
        L-->>R: first result, nothing run
    end
    R-->>G: result
    G->>G: record consumed (once sent, whatever the answer)
    loop every 30 s, at most 10 min (decision 63)
        G->>G: get_active_alerts (metrics MCP): is the incident's alert still firing?
    end
    G->>G: verify: fresh metrics, judged by the model with the time since the fix
```

## 5. What the remediation server can reach (6.3b)
Tested in `test_mcp_servers_boundaries.py`, three of the checks against the running containers.

```mermaid
flowchart LR
    R["remediation MCP server<br/>(no Docker socket, no Docker client, no shell)"]
    R -->|"admin key: catalog actions only"| A["demo admin API"]
    R -->|"ops key: restart only"| F["fault controller<br/>/ops/restart/api or worker"]
    F -->|"Docker socket (only this service)"| D["demo-api / demo-worker containers"]
    A -->|"ends a session only if it blocks others<br/>and is not a superuser"| P[("demo database")]
    R -.->|"refused: any other service,<br/>a path in the name"| X["nothing sent"]
```

## 6. Pause and resume (6.4 to 6.4c)

An incident that stops for any reason pauses with its progress saved, and later continues from its last saved
step. Automatic rules handle temporary problems; a person decides when a limit is reached (decision 51). Built in
6.4 (solid): the harness raises the pause before the stopped step, so the checkpoint ends at the last finished
step (every investigation turn is one); the runner records the kind, the reason and the resume time on the
incident and audits it. 6.4b: the API pauses incidents a stop left unfinished (recent ones continue at once,
older than 24 h wait for a person), a thread continues due pauses every 30 s, the pause, resume and continue
endpoints, and the stale-evidence note. Replays never pause: they hand over as before.

```mermaid
flowchart TD
    RUN["live incident running<br/>(checkpoint after every step,<br/>every investigation turn)"] --> STOP{"why did it stop?"}
    STOP -- "model down or rate-limited" --> AUTO["paused (model): back-off<br/>1, 5, 15, then every 30 min"]
    STOP -- "model's daily budget used up" --> DAILY["paused (model_budget):<br/>until 00:00 UTC"]
    STOP -- "tool server unreachable<br/>(after 2 retries)" --> WAITT["paused (tool_server):<br/>back-off"]
    STOP -- "step limit or<br/>incident budget reached" --> ASK["paused (step_limit, budget):<br/>a person decides"]
    STOP -- "proposal needs approval" --> APPR["awaiting_approval:<br/>LangGraph interrupt"]
    STOP -- "person pressed pause" --> MAN["paused (manual):<br/>until resume"]
    STOP -- "crash or shutdown" --> CRASH["paused (crash)<br/>when the API starts"]
    AUTO --> RES["resume: run the stopped<br/>step again"]
    DAILY --> RES
    WAITT --> RES
    ASK -- "continue: one more<br/>step and cost allowance" --> RES
    ASK -- "hand over" --> ESC["escalated"]
    APPR -- "approve, reject,<br/>request revision" --> RES
    MAN -- "resume" --> RES
    CRASH -- "API starts again:<br/>recent continue,<br/>older than 24 h wait" --> RES
    RES --> STALE{"stopped a long time?"}
    STALE -- "10 min or more" --> NOTE["timeline note with the gap;<br/>diagnosis told the evidence age"]
    STALE -- no --> RUN
    NOTE --> RUN
```

Every pause and resume is written to the audit log; a paused incident never continues silently.

## 7. How each kind of stop is tested (6.4c)

One test per kind of stop runs the real pieces on a throwaway Postgres schema; only the agents are scripted
(they count their calls and fail on cue), so no model or MCP server is needed. Each test checks the incident
does not continue before its rule allows, continues it the way the API would, and checks that no finished step
ran twice and that the audit log holds each pause and resume.

```mermaid
flowchart LR
    subgraph REAL["real, on Postgres"]
        API["API routes<br/>alerts, pause, resume,<br/>continue, approvals"]
        RUN["runner<br/>(run_live)"]
        LOOP["resume loop and<br/>start-up recovery"]
        DB[("incidents, checkpoints,<br/>approvals, audit log")]
    end
    SCRIPT["scripted agents<br/>count calls, fail on cue"]
    API --> RUN
    LOOP --> RUN
    RUN --> SCRIPT
    RUN --> DB
    API --> DB
    LOOP --> DB
    SCRIPT -. "model down x2" .-> T1["back-off 1, then 5 min;<br/>resolved after approval"]
    SCRIPT -. "tool server down" .-> T2["continues at investigate"]
    SCRIPT -. "budget spent" .-> T3["waits; continue allow_more"]
    SCRIPT -. "step limit" .-> T4["waits; continue hand_over"]
    SCRIPT -. "pause pressed mid-step" .-> T5["step finishes, pauses;<br/>resume"]
    SCRIPT -. "process killed" .-> T6["running and queued<br/>pause as crash, both continue"]
```

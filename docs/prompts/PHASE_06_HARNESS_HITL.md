# Phase 6 — Harness engineering and human-in-the-loop (3 days)

**Goal:** the agent can only do what it is allowed to, and nothing consequential happens without a person.
**ADLC concepts:** harness engineering, guardrails, HITL, secure execution, failure recovery, auditability.
**Depends on:** Phase 5 (graph, agents, API) and the Phase 4 remediation MCP server.

## Deliverables
- Harness layer wrapping every tool call.
- Append-only audit log in Postgres.
- Approval workflow: LangGraph `interrupt`, approval API, signed approval tokens, idempotent execution.
- Negative test suite proving the bad paths cannot happen.
- Pause and resume: an incident that stops for any reason pauses with its progress saved and continues from its
  last saved step (decision 51).

## Design notes
- **Harness checks, in order:** agent allowlist, input schema validation, step and budget limits, call with timeout,
  retry only transient errors (max 2), output validation, audit write.
- **Defaults:** 15 steps per incident, 10 s per call, 2 retries, token and cost budget from env.
- **Result size cap (decision 42):** every tool result is cut to a fixed size (from env) before it reaches a
  model, with a note that it was cut. Required before any agent is given the third-party Prometheus server.
- **Breach behaviour:** end the run safely or escalate to a human. **IMPORTANT:** never continue silently.
- **Audit log:** who (agent or person), what (tool or decision), arguments, result, timestamp, incident id, approval id.
  The application DB role has INSERT and SELECT only; UPDATE and DELETE are revoked, so the log is append-only.
- **Approval record:** bound to incident id, action, parameters and proposal version; expires (default 15 minutes).
  Statuses: `pending`, `approved`, `rejected`, `revision_requested`, `expired`, `consumed`.
- **Approval token:** HMAC-signed over the bound fields with `APPROVAL_SIGNING_KEY` (add to `.env.example`).
  **IMPORTANT:** the remediation MCP server verifies the token itself, so a compromised agent cannot skip approval.
- **Idempotency:** an idempotency key per execution; a replay returns the first result and runs nothing.
- **Changing the proposal** (new version or parameters) invalidates any earlier approval.
- **Endpoints:** `GET /approvals/pending`, `POST /approvals/{id}` with `approve`, `reject` or `request_revision` and a comment.
- **Execution path:** the remediation server calls the demo admin API, or `/ops/restart` for `restart_service`
  (decision 18). `terminate_blocking_session` is refused by the demo app unless the session is currently blocking others.
- **No-action proposals:** `escalate_to_human` and `no_action_monitor` need no approval token and execute nothing; they are still audited.
- **Eval mode:** auto-approval exists only behind an explicit eval flag, is audited as such, and is disabled by default.

- **Pause and resume (decision 51):** a live incident that stops for any reason gets status `paused` with a
  reason and a resume rule, and later continues from its last saved step without repeating finished work.
  - Model unavailable, rate-limited or daily budget used up: resume automatically after 1, 5, 15 minutes, then
    every 30 minutes, or after the daily budget resets.
  - Tool server down (after the harness's 2 retries): resume automatically when it answers again.
  - Incident cost or token budget reached, or step limit reached: pause and ask a person, who continues with
    more budget or steps, or hands the incident over. This is the "escalate to a human" breach behaviour.
  - Waiting for approval: the LangGraph interrupt; resumes on the approval decision.
  - Paused by a person: resumes on request. Crash or shutdown: the API resumes queued and running incidents on start.
  - Each investigation turn (model turn and tool call) is its own checkpointed step, so a resume repeats at most
    the one call that was cut off.
  - Stale evidence: a resumed live incident gets a timeline note with the gap, diagnosis is told the evidence
    age, verification always re-checks the live system, and old approvals expire.
  - Endpoints: `POST /incidents/{id}/pause`, `POST /incidents/{id}/resume`, `POST /incidents/{id}/continue`
    (more steps or budget). A pause takes effect at the next step boundary.
  - Every pause and resume is audited. **IMPORTANT:** a paused incident never continues silently; only its
    resume rule or a person resumes it.

## Tasks
### 6.1 Prompt — Harness
> Read AGENTS.md, docs/MASTER_PROMPT.md, STATUS.md and this file. Build a harness layer that wraps every
> tool call: per-agent tool allowlists (investigation cannot execute remediation), max steps per incident
> (default 15), per-call timeout (10s), retries (max 2, transient errors only), token/cost budget per
> incident, input/output schema validation, and an append-only audit log in Postgres (who, what, args,
> result, timestamp). Breaching a limit ends the run safely or escalates — never silently continues.
> Injection flag: a simple pattern check on tool results marks instruction-like text (for example "ignore
> previous", role changes, or catalog action names inside log or change text). A match is recorded in the audit
> log and on the incident for the approval view; it never blocks or edits the data (decision 35).

### 6.2 Prompt — Approval workflow
> Use LangGraph `interrupt` to pause before remediation. Approval is bound to incident id + action +
> parameters + proposal version and expires (e.g., 15 min). Changing the proposal invalidates approval.
> Endpoints: `GET /approvals/pending`, `POST /approvals/{id}` (approve / reject / request_revision with comment).
> The remediation MCP server verifies the approval token itself. Idempotency key prevents double execution.

### 6.3 Prompt — Negative tests
> Tests that must pass: no approval → no execution; expired, rejected or mismatched approval → no execution;
> replayed approval → no second execution; tool timeout → retry then escalate; step limit → safe stop;
> every executed action has an audit record.

### 6.4 Prompt — Pause and resume
> Add the `paused` status with a reason and a resume rule for each kind of stop (model, tool server, budget, step
> limit, approval, manual, crash). Make every investigation turn its own checkpointed step. On start, the API resumes
> queued and running incidents; a background loop resumes paused incidents whose rule allows. Add the pause,
> resume and continue endpoints and the stale-evidence note. Audit every pause and resume.

## Tests
- Allowlist: investigation calling `execute_action` is blocked and audited.
- No approval, expired, rejected, revision-requested, mismatched parameters, replayed approval: nothing executes.
- Tampered token is refused by the remediation server.
- Tool timeout retries twice then escalates; non-transient errors do not retry.
- Step limit and budget limit stop the run safely.
- The app DB role cannot UPDATE or DELETE audit rows.
- Every executed action has exactly one audit record.
- A tool result with planted instruction text is flagged and audited, and passed on unchanged; ordinary logs are not flagged.
- The remediation server cannot restart a service outside the allowlist and has no Docker access.
- `terminate_blocking_session` on a non-blocking session is refused.
- Each kind of stop pauses and resumes from its last saved step, with no finished step run twice: the model fails
  then recovers, a tool server stops then restarts, the budget runs out then a person allows more, the step limit
  is reached, a person pauses and resumes, the API is killed with incidents running and queued.
- A paused incident does not resume before its rule allows; every pause and resume has an audit record.

## Risks
- **Approval bypass through a side path:** only the harness-wrapped execution step may call `execute_action`; the server check is the second lock.
- **Clock and expiry bugs:** inject the clock in tests instead of sleeping.
- **Over-engineering:** keep the harness small and readable; one module per concern.
- **Approver fatigue:** the approval view must show evidence, risk and diff; plan for it in Phase 8.

## Success criteria (all must be true to close the phase)
- End-to-end live runs: one fault per group (easy, latency, errors) goes fault → diagnosis → approval via API → fix →
  verification → resolved; `bad_input_batch` ends `escalated`. (`transient_spike` ending `closed_no_action` moved to
  Phase 7 by the owner on 2026-12-28, decision 66: it is proposal accuracy, to be tuned on the validation split.)
- Every kind of pause (model, tool server, budget, step limit, approval, manual, crash) resumes from its last saved
  step without repeating finished work.
- All negative tests pass; zero unaudited actions; STATUS.md updated.

## Checklist
- [x] Read AGENTS.md, MASTER_PROMPT.md, STATUS.md; confirm Phase 5 is closed
- [x] 6.1 Tool allowlists per agent
- [x] 6.1b Step limit, timeouts, retries, token/cost budget, tool-result size cap (decision 42)
- [x] 6.1c Schema validation on every tool call
- [x] 6.1d Append-only audit log (UPDATE/DELETE revoked)
- [x] 6.1e Injection flag on tool results (audited, shown to the approver, never blocks)
- [x] 6.2 LangGraph interrupt before remediation
- [x] 6.2b Approval bound to incident + action + params + version, with expiry
- [x] 6.2c Approval endpoints; signed token; remediation server verifies it; idempotency key
- [x] 6.2d `APPROVAL_SIGNING_KEY` documented in `.env.example`
- [x] 6.3 All negative tests pass (no/expired/rejected/mismatched/replayed approval, timeout, step limit)
- [x] 6.3b Restart allowlist, no Docker access and non-blocking-session refusal tested
- [x] 6.4 Paused status with reason and resume rule; every investigation turn its own checkpointed step
- [x] 6.4b API resumes queued, running and due paused incidents; pause, resume and continue endpoints; stale-evidence note
- [x] 6.4c Tests for each kind of stop (model, tool server, budget, step limit, manual, API killed)
- [x] Live end-to-end runs: one per group resolved; escalate case ends correctly; one incident paused and resumed (`docs/phase6_live_results.md`; no-action case moved to Phase 7, decision 66)
- [x] `.\tasks.ps1 check` passes; STATUS.md updated; one-line log entry added

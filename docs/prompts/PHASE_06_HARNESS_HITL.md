# Phase 6 — Harness engineering and human-in-the-loop (3 days)

**Goal:** the agent can only do what it is allowed to, and nothing consequential happens without a person.
**ADLC concepts:** harness engineering, guardrails, HITL, secure execution, failure recovery, auditability.

## 6.1 Prompt — Harness
> Read AGENTS.md, docs/MASTER_PROMPT.md, STATUS.md and this file. Build a harness layer that wraps every
> tool call: per-agent tool allowlists (investigation cannot execute remediation), max steps per incident
> (default 15), per-call timeout (10s), retries (max 2, transient errors only), token/cost budget per
> incident, input/output schema validation, and an append-only audit log in Postgres (who, what, args,
> result, timestamp). Breaching a limit ends the run safely or escalates — never silently continues.

## 6.2 Prompt — Approval workflow
> Use LangGraph `interrupt` to pause before remediation. Approval is bound to incident id + action +
> parameters + proposal version and expires (e.g., 15 min). Changing the proposal invalidates approval.
> Endpoints: `GET /approvals/pending`, `POST /approvals/{id}` (approve / reject / request_revision with comment).
> The remediation MCP server verifies the approval token itself. Idempotency key prevents double execution.

## 6.3 Prompt — Negative tests
> Tests that must pass: no approval → no execution; expired, rejected or mismatched approval → no execution;
> replayed approval → no second execution; tool timeout → retry then escalate; step limit → safe stop;
> every executed action has an audit record.

## Success criteria (all must be true to close the phase)
- End-to-end live run: fault → diagnosis → approval via API → fix → verification → resolved.
- All negative tests pass; zero unaudited actions; STATUS.md updated.

## Checklist
- [ ] 6.1 Tool allowlists per agent
- [ ] 6.1b Step limit, timeouts, retries, token/cost budget
- [ ] 6.1c Schema validation on every tool call
- [ ] 6.1d Append-only audit log
- [ ] 6.2 LangGraph interrupt before remediation
- [ ] 6.2b Approval bound to incident + action + params + version, with expiry
- [ ] 6.2c Approval endpoints; remediation server verifies token; idempotency key
- [ ] 6.3 All negative tests pass (no/expired/rejected/mismatched/replayed approval, timeout, step limit)
- [ ] Live end-to-end run: fault → approval → fix → verified recovery
- [ ] `.\tasks.ps1 check` passes; STATUS.md updated

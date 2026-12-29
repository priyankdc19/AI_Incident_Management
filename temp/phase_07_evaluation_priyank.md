# Phase 7 reading summary: evaluation and Langfuse (for Priyank)

Current state (2026-12-29): **7.1 and 7.1b done.** Updated after every task.

## What Phase 7 is for
Phases 5 and 6 made the agents work and made them safe. Phase 7 measures how well they work, with numbers you
can defend: recorded incidents scored against the fault controller's answers, compared with simple baselines,
with confidence intervals, and the test split run only once. It also adds tracing, so you can open any incident
and see exactly what each agent did.

## 7.1 and 7.1b Tracing with Langfuse
**What a trace is.** A trace is the record of one piece of work, made of nested *spans* (timed boxes). Langfuse
(Cloud, free tier) stores and shows them. Our rule: **one trace per incident.** Its id is made from the incident
id, so every run of the incident (the first run, the continuation after a pause, the resume after approval)
lands in the same trace. The id is saved on the incident, and `GET /incidents/{id}` returns a `trace_url` link.

**What is inside.** Each run is a root span, and under it:
- one span per workflow step (triage, each investigation turn, diagnose, ...);
- one *generation* per model call: the prompt, the reply, tokens, and the cost OpenRouter reported;
- one *tool* span per MCP call, including calls the allowlist refused;
- one *retriever* span per knowledge search, with its queries, hits and citations.
A pause or a wait for approval ends a step's span as what it is, not as an error.

**Safety.** The approval token is replaced by `<redacted>` before anything leaves the laptop (checked: the live
trace has no raw token). Tracing is off unless both keys are in `.env`, so tests and CI send nothing;
`LANGFUSE_TRACING=false` turns it off even with keys.

**Keys.** Langfuse changed its key format: the public key is now the project id (it starts `cmy...`), the secret
key starts `sk-lf-`. The host variable is `LANGFUSE_BASE_URL`.

**Checked live.** One `worker_paused` incident, resolved through approval: one trace with 83 observations
(22 steps, 23 model calls, 33 tool calls, 3 retrievals), cost $0.0134.

**Watch the free tier.** It counts observations per month. At about 80 per incident, the evaluation runs could
use it up; 7.2 decides whether evaluation runs are traced, sampled or not traced.

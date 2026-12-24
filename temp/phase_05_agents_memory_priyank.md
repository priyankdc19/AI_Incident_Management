# Phase 5 reading: LangGraph agents and memory

Written 2026-12-24 at the start of Phase 5 and updated after each task. Current state (2026-12-24): **5.0 and 5.1 done.**

The file has two halves:

- **Part A, background.** The ideas Phase 5 rests on: LangGraph, LangChain adapters, structured output,
  checkpoints and memory.
- **Part B, what was built.** Each task: what exists now, how it works and why.

---

# Part A: background

## A1. What LangGraph is

LangGraph runs a workflow as a **graph**. The **state** is one typed object that holds everything known about
an incident (the alert, the evidence collected, the diagnosis so far). **Nodes** are ordinary Python functions,
one per step ("triage", "investigate", "diagnose"...); each reads the state and returns the fields it changes.
**Edges** say which node runs next, and a *conditional* edge picks the next node from the state, for example
"not enough evidence yet, go back to investigate". A **checkpointer** saves the state to Postgres after every
node, so a run that crashes or waits for a human can pick up exactly where it stopped.

## A2. What a LangChain adapter is

Every model provider has its own API. A LangChain **adapter** is a small wrapper that makes them all look the
same: you send a list of messages and get a message back, with token counts attached. We use only these
wrappers (decision 13), not LangChain's ready-made "agents", because those run their own hidden loop of tool
calls, and the Phase 6 harness must be the one that limits and logs every step.

## A3. Reducers: how several steps add to one list

Normally a node's returned value replaces the old one. For lists that grow over the run (the evidence, the
timeline) we attach a **reducer** that says "add to the list instead". So the investigation step returns only
the new evidence it found, and LangGraph appends it. This is why a second investigation round keeps the
evidence from the first.

## A4. Why a checkpoint is a security question

A checkpoint is the saved state, written to Postgres after every step. To load it back, LangGraph turns the
stored bytes into Python objects again. By default it will rebuild any class named in the data, so someone who
could write to those tables could make the workflow run code of their choosing. We give it a fixed list of our
own state classes, and it refuses everything else.

---

# Part B: what was built

## B1. Task 5.0: model access through LangChain adapters

**What exists now.** `services/incidentpilot/src/incidentpilot/llm.py` has:

- `chat_model()`: the agent model, `openai/gpt-6-luna` on OpenRouter, as a LangChain chat model. With
  `local=True` it returns the offline fallback, `qwen3:4b` in Ollama on the laptop.
- `LLMClient`: the simple "send text, get text plus cost" client that the Phase 4 knowledge search already
  used. Same methods as before, but it now runs on the same adapters inside.

**Why wrap instead of rewrite.** The knowledge search was measured in Phase 4 (recall 78-85%). Keeping its
interface means none of that code changed, and every model call in the system still goes through one place,
which Langfuse will trace in Phase 7.

**How we know nothing changed.** Checked against the real services: the request sent to OpenRouter is the same
as before, the reply still reports its cost and cached tokens, and an embedding from the new adapter is
bit-for-bit identical to one from the old direct call. So the Qdrant index built in Phase 4 is still valid.

**One deliberate setting.** The adapters' own automatic retries are switched off. In Phase 6 the harness decides
when to retry (at most 2, only for temporary errors) and writes every attempt to the audit log; a hidden retry
inside the adapter would make that log wrong.

## B2. Task 5.1: the incident state and the workflow graph

**What exists now.** `services/incidentpilot/src/incidentpilot/workflow/`:

- `state.py`: `IncidentState` and its parts: the alert as received, triage (severity and signal), evidence
  (each item has an id and a one-line summary; later steps see only those, decision 43), the knowledge result
  from Phase 4, the diagnosis, the proposal, the verification, the outcome and a timeline.
- `graph.py`: the steps and the rules that connect them.
- `checkpoint.py` and `settings.py`: saving the state in Postgres.

**The route an incident takes.**

```
triage -> investigate -> retrieve_knowledge -> diagnose -+-> propose_remediation -+-> approval -> verify -> report
              ^                                          |                        +-> verify (no_action_monitor)
              +------ not enough evidence (max 2) -------+                        +-> escalate (escalate_to_human)
                                                         +-> escalate (confidence below 0.6) ----------> report
```

Any step that gives up (for example, its model answer could not be read twice) also goes to `escalate`.

**Why the routing is code, not the model.** The model fills in facts ("is there enough evidence?", "how sure
am I?"), and plain Python decides what runs next. That makes every path testable without a model, keeps the
loop bounded no matter what the model says, and means the final outcome (`resolved`, `closed_no_action`,
`escalated`) is calculated from the verification, not claimed by an agent.

**The rules the state enforces by itself.** A diagnosis with an empty `ruled_out` list is rejected; so is a fact
that cites no evidence, and a proposal whose action is not in the catalog or has wrong parameters. These are
checked when the object is created, before any later step can use it.

**Approval is a placeholder.** It records "not requested" and nothing is executed. Phase 6 adds the real pause
for a human decision and the execute step.

**Where the saved state lives.** A new `workflow` schema in the `incidentpilot` database, owned by IncidentPilot's
own login. That login still cannot read the ground truth (checked again on the real database).

**How we know it works.** 15 tests with scripted fake agents cover every route above, the loop limit, the
validation rules and the class allowlist. One test crashes a run in the middle on the real Postgres, then starts
a fresh graph and connection: the run continues from the saved state, and the first three steps are not repeated.

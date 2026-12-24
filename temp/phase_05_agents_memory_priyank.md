# Phase 5 reading: LangGraph agents and memory

Written 2026-12-24 at the start of Phase 5 and updated after each task. Current state (2026-12-24): **5.0 done.**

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

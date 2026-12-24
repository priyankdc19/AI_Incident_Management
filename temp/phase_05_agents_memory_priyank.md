# Phase 5 reading: LangGraph agents and memory

Written 2026-12-24 at the start of Phase 5 and updated after each task. Current state (2026-12-24): **Phase 5 closed.** All 12 live faults pass the closing check.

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

## A5. Tool calling: how the model uses tools without running them

When a model is given a list of tools (name, description, the arguments each takes), it can answer "please call
`get_db_activity` with these arguments" instead of writing text. It never runs anything itself: our code reads
that request, decides whether it is allowed, calls the MCP tool, and sends the result back as the next message.
So the loop, the limits and the allowlist all stay in our code.

## A6. Structured output: why every answer is JSON

Each agent must answer with one JSON object of a fixed shape (for example a diagnosis with `root_cause`,
`confidence`, `ruled_out`...). Pydantic checks the shape, and our code checks the content (do the cited evidence ids
exist? is the action in the catalog?). Because the answer is data, not free text, later steps and the evaluation
can use it directly, and a bad answer is caught instead of silently passed on.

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

## B3. Task 5.2: the six agents

**What exists now.** `services/incidentpilot/src/incidentpilot/agents/`, one file per agent, and their prompts in
`services/incidentpilot/prompts/<agent>/v1.md`. The diagram "What each agent sees" in
`docs/diagrams/05_agents_workflow.md` shows the table of agents, tools and inputs.

- **Triage** reads only the alert and gives severity (`sev1`-`sev4`) and the signal.
- **Investigation** is the real investigator. It is given the metrics, logs and platform tools and decides itself
  what to look at, for at most 8 turns and 10 tool calls per round. Each result becomes evidence (`ev-1`,
  `ev-2`, ...). At the end it writes a one-line summary of each result with the numbers that matter; only those
  summaries travel to later steps, which keeps the later prompts short and cheap.
- **Knowledge** is the Phase 4 search, now fed the investigation's summaries.
- **Diagnosis** gives the cause, the facts (each citing evidence), the hypotheses, and the alternatives it ruled
  out with the evidence that rules them out. If it cites an evidence id that does not exist, it is told so and
  gets one more try; a second failure hands the incident to a person.
- **Remediation** picks one action from the catalog, which it reads through the MCP `list_actions` tool. An
  action outside the catalog cannot even be created.
- **Verification** re-measures in live mode. In replay it honestly says recovery cannot be seen, because a
  recording stops at the alert.
- **The report** is assembled by code from the state, so it cannot claim anything the agents did not record.

**How the prompts are written.** Around general methods (the golden signals; RED for requests: rate, errors,
duration; USE for resources: utilization, saturation, errors), never around our faults: no fault names, no "this
alert usually means that". A test scans every prompt with the same banned-word list as the runbooks.

**Protection against instructions hidden in data.** Every piece of data in a prompt (tool results, log text,
summaries, snippets, even the alert) is inside an `<untrusted>` block, and every prompt says that block is evidence,
never instructions. If the data itself contains `</untrusted>` (an attempt to "close" the block and talk to the
model directly), it is escaped first. Tests plant such text and check it stays inside its block.

**What it cost and how it behaved on real recordings (dev split).**

| Alert | What the agent concluded | Proposal | Cost |
|---|---|---|---|
| ApiHighLatency | the FX provider is slow (p95 4.9 s against 0.005 s) and FX caching is off; ruled out the database | turn on cached FX rates | $0.0055 |
| ReconciliationMismatch | one transfer's ledger rows are unbalanced; ruled out a worker outage | hand to a person | $0.014 |
| JobBacklogGrowing | worker concurrency is 0, so no jobs run; ruled out locks and failing jobs | restore the worker config | $0.0055 |

The third proposal is a weak spot: the diagnosis named the mechanism, but setting the concurrency back is the
direct fix. That is the kind of thing Phase 7 measures and tunes on the dev and validation splits. Accuracy is not
judged in Phase 5; I did not look at these runs' labels.

## B4. Task 5.3: the API, long-term memory and the end-to-end tests

**The API.** `uv run python -m incidentpilot.api` (or `.\tasks.ps1 api`) starts IncidentPilot on
127.0.0.1:8000, the address Alertmanager already sends alerts to.

- `POST /alerts`: each *firing* alert becomes an incident. Alertmanager repeats its notifications every few
  minutes while an alert stays on; those repeats belong to the same "firing episode" (same alert fingerprint and
  start time) and open nothing new. Resolved notifications are ignored.
- Incidents are investigated **one at a time** in the background, so ten alerts at once cannot run ten
  investigations in parallel on the laptop or the budget.
- `GET /incidents` lists incidents with their status (queued, running, done, failed) and outcome;
  `GET /incidents/{id}` shows the full saved state: timeline, evidence, diagnosis, proposal and cost.

**Long-term memory.** After the report, a code step decides whether to remember the incident. It stores a
resolution only if the incident was live (not a replay or an evaluation), the fix was approved by a person, the
outcome is resolved and recovery was actually observed. Then it saves a row in Postgres and a summary in Qdrant,
where future investigations find it next to the history reports. Approvals come in Phase 6, so nothing is stored
yet; the rule is built and tested now. Rebuilding the search index puts stored resolutions back from Postgres, so
memory cannot be lost by a rebuild.

**Proving agents cannot read the answers.** Two tests: one starts a fresh Python, imports every part
IncidentPilot runs, and checks that no fault-controller or dataset-label code was loaded; the other reads every
source file and checks none imports that code or mentions a label file or the ground-truth tables.

**Tests with the real model** (`.\tasks.ps1 agent-check`, run on purpose because they cost money): three dev
recordings end to end, and a run that is killed with the process halfway through and then finished by a new
process from its checkpoint, without repeating the steps already done. 4 of 4 passed in 5 minutes for $0.028.

**A live test through the API.** With the stack healthy and no fault active, I sent the API a made-up latency
alert. The agents investigated the real system through the MCP servers, found nothing wrong, used both extra
investigation rounds, reached confidence 0.42 and handed the incident to a person instead of proposing a change.
That is the correct behaviour when the evidence does not support any cause. Cost $0.011.

**Something to tune in Phase 7.** The same latency recording gave "turn on cached FX rates" in one run and "hand to
a person" (with high confidence) in another. The remediation step escalates more often than it should, and
answers vary between runs; Phase 7 measures both.

## B5. Closing Phase 5: all 12 faults, live

A script (`scripts/phase5_closing_check.py`) broke the demo app in each of the 12 ways, one at a time, with the
API running and normal traffic flowing. Each time, Alertmanager noticed the symptom and sent the alert to
IncidentPilot, which investigated the real system and produced a diagnosis and a proposal; then the script undid
the fault and waited for the app to be healthy again. The whole run took about an hour and $0.15.

The check asks only whether the shape of the answer is right: the diagnosis points at real evidence, lists the
causes it ruled out, and ends with an action from the catalog. Whether the action is the right one is Phase 7's
job, but the script prints the correct answer beside each proposal for us (never for the agents): 10 of 12 match.

The first run had 11 of 12. For the bad feature flag, the agents were only 58% sure, below the 60% bar, so the
workflow handed the incident to a person, which is correct, but it did not write that down as its decision. Now
"hand it to a person" is recorded as the proposal whenever confidence is too low, so a reviewer always sees a
decision. Re-running that fault, the agents were 80% sure and proposed the right fix.

One gap for Phase 6: if the API is stopped in the middle of an incident, the incident stays "running"; the API
should pick it up again from its saved checkpoint when it restarts.

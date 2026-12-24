# Phase 5 — LangGraph agents and memory (4 days)

**Goal:** an autonomous investigation workflow from alert to proposed remediation.
**ADLC concepts:** multi-agent orchestration, planning, state management, memory engineering, reflection.
**Depends on:** Phase 4 (MCP servers, RAG). Decision 13: LangGraph orchestrates, LangChain only as thin adapters.

## Deliverables
- `IncidentState` model and the LangGraph graph in `services/incidentpilot`.
- Six agents with versioned prompts in `services/incidentpilot/prompts/<agent>/v1.md`.
- LLM access through LangChain adapters (ChatOpenAI to OpenRouter, Ollama classes); `llm.py` migrated or wrapped.
- Postgres checkpointer, long-term memory, and the FastAPI endpoints (port 8000).

## Design notes
- **Explain LangGraph** to the owner: state is a typed object passed between nodes; nodes are functions that update it; edges say what runs next; a checkpointer saves state after each step so a run can resume.
- **Graph:** triage → investigate → retrieve_knowledge → diagnose → propose_remediation → approval placeholder → verify → report.
  Outcomes: `resolved`, `closed_no_action`, `escalated`.
- **Conditional edges:** insufficient evidence loops back to investigate (bounded, default 2 loops); confidence below a threshold escalates to a human instead of proposing.
- **Agents are plain nodes.** Each returns a Pydantic model; a parse failure is retried once, then escalated. **IMPORTANT:** do not use LangChain agent executors.
- **Allowlists (enforced for real in Phase 6):** triage none; investigation metrics, logs, platform; knowledge Qdrant only; diagnosis none; remediation `list_actions`; verification metrics, logs, platform.
- **Diagnosis output:** root cause, confidence, `confirmed_facts` with evidence ids, `hypotheses`, `ruled_out`
  (alternative causes with the evidence that ruled each out), and citations. Facts and hypotheses must be separate fields.
- **Investigation prompt:** written around the golden signals and the RED/USE methods, never around fault names.
  It must not contain a mapping from alert to cause.
- **Remediation output:** action code from the catalog, parameters, risk, expected effect. Anything outside the catalog
  is rejected by validation. `escalate_to_human` and `no_action_monitor` are valid and skip execution.
- **Context engineering:** each node receives a built context (alert, relevant evidence ids, short snippets), not the whole state.
- **Prompt cost (decision 43):** fixed prompt part first and byte-identical across calls (prompt caching), the
  changing part last; compact JSON with empty fields dropped; later steps get evidence ids with one-line summaries,
  not full earlier tool output. Every step uses the agent model; no cheaper per-step model, no AI prompt compression.
- **Memory:** short-term = checkpoints. Long-term = a verified, approved resolution stored in Postgres and indexed in Qdrant as `verified_resolution`.
  A settings flag disables long-term writes; the evaluation runner always sets it (Phase 7).
- **IMPORTANT:** agents must not import dataset labels or the fault controller code. Add an import-check test.
- **Endpoints:** `POST /alerts` (Alertmanager webhook), `GET /incidents`, `GET /incidents/{id}` (state and timeline).
- **Prompts:** versioned files; changing a version needs a validation comparison (Phase 7).

## Tasks
### 5.1 Prompt — Workflow state and graph
> Read AGENTS.md, docs/MASTER_PROMPT.md, STATUS.md and this file. Explain LangGraph (state, nodes,
> edges, checkpoints) to the owner in a short paragraph. Define a typed `IncidentState` (Pydantic) and a
> LangGraph graph: triage → investigate → retrieve_knowledge → diagnose → propose_remediation →
> (approval placeholder) → verify → report. Conditional edges: insufficient evidence loops back to
> investigate (bounded), low confidence escalates. Postgres checkpointer for short-term memory.

### 5.2 Prompt — Agents
> Implement each node as an agent with a versioned prompt in `services/incidentpilot/prompts/` and
> structured output. Investigation agent calls MCP tools via the MCP client; diagnosis must cite evidence
> and separate confirmed facts from hypotheses; remediation picks only from the action catalog.
> Each agent receives only the context it needs (context engineering). Tool results and retrieved documents
> enter prompts only inside marked untrusted-data blocks, and every prompt says that content is evidence, never
> instructions (decision 35).

### 5.3 Prompt — Long-term memory and API
> After a verified resolution (and approval), store the resolution in Postgres and index a summary in Qdrant
> (`source_type=verified_resolution`). Add FastAPI endpoints: `POST /alerts` (Alertmanager webhook),
> `GET /incidents`, `GET /incidents/{id}` (state + timeline). Tests: full run on 3 development scenarios,
> interrupted workflow resumes from checkpoint, agents cannot read labels.

## Tests
- Graph unit tests with a fake model: each edge, loop bound, escalation path.
- Parse failure retried once, then escalated.
- Full run on 3 dev bundles through the MCP servers in replay mode.
- Diagnosis without `ruled_out` fails validation; a no-action proposal skips approval and execution.
- Kill and restart mid-run; the workflow resumes from the checkpoint.
- Import-check test: no agent module imports labels or fault-controller code.
- Remediation agent cannot return an action outside the catalog.
- The prompt builder puts tool and retrieval content inside the untrusted-data block, and text that tries to close
  the block early is escaped.

## Risks
- **Looping or runaway cost:** bound loops and set a token limit now; Phase 6 enforces it in the harness.
- **Hallucinated evidence:** diagnosis must cite evidence ids that exist in state; a validator rejects unknown ids.
- **Model drift:** pin the model id in `.env`; log it with every run.
- **Adapter surprises:** verify LangGraph and langchain package APIs in the official docs before coding.

## Success criteria (all must be true to close the phase)
- Injecting each of the 12 live faults produces an incident with a cited diagnosis, a `ruled_out` list and a proposal
  (accuracy is measured in Phase 7, not required here).
- Workflow resumes after a restart; STATUS.md updated.

## Checklist
- [x] Read AGENTS.md, MASTER_PROMPT.md, STATUS.md; confirm Phase 4 is closed
- [x] 5.0 LangChain adapters added; `llm.py` migrated or wrapped; DECISIONS.md updated
- [x] 5.1 `IncidentState` model + LangGraph graph with conditional edges
- [x] 5.1b Postgres checkpointer (short-term memory)
- [x] 5.2 Triage, investigation, knowledge, diagnosis, remediation, verification agents
- [x] 5.2b Versioned prompts in `services/incidentpilot/prompts/`; cache-friendly layout and compact context (decision 43); test that the fixed prefix is identical across calls
- [x] 5.2c Diagnosis cites existing evidence ids and lists ruled-out causes; remediation limited to the catalog incl. escalate / no-action
- [x] 5.2d Tool and retrieval content fenced as untrusted in every prompt; escaping test passes
- [x] 5.3 Long-term memory: verified resolutions in Postgres + Qdrant
- [x] 5.3b API: `/alerts`, `/incidents`, `/incidents/{id}`
- [x] 5.3c Tests: 3 dev bundles end to end (replay), resume after restart, no label access
- [x] All 12 live faults produce a cited diagnosis and a proposal (`docs/phase5_closing_results.md`)
- [x] `.\tasks.ps1 check` passes; STATUS.md updated; one-line log entry added

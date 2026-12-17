# Phase 5 — LangGraph agents and memory (4 days)

**Goal:** an autonomous investigation workflow from alert to proposed remediation.
**ADLC concepts:** multi-agent orchestration, planning, state management, memory engineering, reflection.

## 5.1 Prompt — Workflow state and graph
> Read AGENTS.md, docs/MASTER_PROMPT.md, STATUS.md and this file. Explain LangGraph (state, nodes,
> edges, checkpoints) to the owner in a short paragraph. Define a typed `IncidentState` (Pydantic) and a
> LangGraph graph: triage → investigate → retrieve_knowledge → diagnose → propose_remediation →
> (approval placeholder) → verify → report. Conditional edges: insufficient evidence loops back to
> investigate (bounded), low confidence escalates. Postgres checkpointer for short-term memory.

## 5.2 Prompt — Agents
> Implement each node as an agent with a versioned prompt in `services/incidentpilot/prompts/` and
> structured output. Investigation agent calls MCP tools via the MCP client; diagnosis must cite evidence
> and separate confirmed facts from hypotheses; remediation picks only from the action catalog.
> Each agent receives only the context it needs (context engineering).

## 5.3 Prompt — Long-term memory and API
> After a verified resolution (and approval), store the resolution in Postgres and index a summary in Qdrant
> (`source_type=verified_resolution`). Add FastAPI endpoints: `POST /alerts` (Alertmanager webhook),
> `GET /incidents`, `GET /incidents/{id}` (state + timeline). Tests: full run on 3 development scenarios,
> interrupted workflow resumes from checkpoint, agents cannot read labels.

## Success criteria (all must be true to close the phase)
- Injecting each of the 3 live faults produces an incident with a cited diagnosis and a proposed action.
- Workflow resumes after a restart; STATUS.md updated.

## Checklist
- [ ] 5.1 `IncidentState` model + LangGraph graph with conditional edges
- [ ] 5.1b Postgres checkpointer (short-term memory)
- [ ] 5.2 Triage, investigation, knowledge, diagnosis, remediation, verification agents
- [ ] 5.2b Versioned prompts in `services/incidentpilot/prompts/`
- [ ] 5.2c Diagnosis cites evidence; remediation limited to action catalog
- [ ] 5.3 Long-term memory: verified resolutions in Postgres + Qdrant
- [ ] 5.3b API: `/alerts`, `/incidents`, `/incidents/{id}`
- [ ] 5.3c Tests: 3 dev scenarios end to end, resume after restart, no label access
- [ ] All 3 live faults produce a cited diagnosis and proposed action
- [ ] `.\tasks.ps1 check` passes; STATUS.md updated

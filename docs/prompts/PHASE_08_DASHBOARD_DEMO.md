# Phase 8 — React dashboard and demo (3 days)

**Goal:** a clean, professional UI and a recorded end-to-end demo for the director.
**FDE concepts:** stakeholder communication, business value, production roadmap.

## 8.1 Prompt — Dashboard
> Read AGENTS.md, docs/MASTER_PROMPT.md, STATUS.md and this file. In `frontend/` build a React +
> TypeScript + Vite + Tailwind app (TanStack Query for API state) with five views: Command Center
> (service health + active incidents), Incident Timeline (agent steps, tool calls, evidence with citations),
> Approval Center (approve/reject/revise with full context and risk), Knowledge & Memory (retrieved and
> stored resolutions), Evaluation (latest report metrics). Live updates via polling or SSE from FastAPI.
> All numbers come from real runs. Add a dockerized build to compose.

## 8.2 Prompt — Demo control and docs
> Add an admin "Inject fault" panel that calls the fault controller (clearly labelled as demo tooling).
> Write the README: problem, architecture diagram (Mermaid), quick start, demo script, evaluation results,
> safety design, limitations, and production roadmap (auth, real monitoring integrations, shadow mode,
> security review). Add `scripts/demo.ps1` that resets the stack to a healthy baseline.

## 8.3 Demo recording (owner)
Record 5–8 minutes: healthy app → inject DB pool exhaustion → alert → agents investigate (show Langfuse
trace) → approval → recovery verified → evaluation dashboard → closing slide on business value.

## Success criteria (all must be true to close the phase)
- Fresh clone + README steps reproduce the demo; video recorded; repo ready to share on GitHub.

## Checklist
- [ ] 8.1 React + TS + Vite + Tailwind scaffold, strict TS, ESLint
- [ ] 8.1b Command Center view
- [ ] 8.1c Incident Timeline view
- [ ] 8.1d Approval Center view
- [ ] 8.1e Knowledge & Memory view
- [ ] 8.1f Evaluation view
- [ ] 8.1g Every view verified in the browser with Playwright MCP
- [ ] 8.2 Admin fault-injection panel (labelled demo tooling)
- [ ] 8.2b README with Mermaid diagram, quick start, results, safety, roadmap
- [ ] 8.2c `scripts/demo.ps1` resets to healthy baseline
- [ ] 8.3 Demo video recorded (5–8 min)
- [ ] Fresh clone reproduces the demo from README

# Phase 8 — React dashboard and demo (3 days)

**Goal:** a clean, professional UI and a recorded end-to-end demo.
**FDE concepts:** stakeholder communication, business value, production roadmap.
**Depends on:** Phases 5–7 (API, approvals, evaluation reports, fault controller).

## Deliverables
- `frontend/`: React + TypeScript (strict) + Vite + Tailwind + TanStack Query, with five views, dockerized in compose.
- Admin "Inject fault" panel labelled as demo tooling.
- Final README: problem, Mermaid diagram, quick start, demo script, results with the baseline table, how labels are
  validated (inject–fix–recover), safety design, limitations, roadmap.
- `scripts/demo.ps1` that resets the stack to a healthy baseline.
- A 5–8 minute demo recording.

## Design notes
- **Views:** Command Center (service health, active incidents), Incident Timeline (agent steps, tool calls, evidence with citations),
  Approval Center, Knowledge & Memory, Evaluation.
- **Approval Center must show:** the diagnosis, cited evidence, proposed action and parameters, risk, expected effect, expiry,
  and approve, reject and request-revision with a comment. **IMPORTANT:** this is the human safety gate; it must be unambiguous.
- **Data:** all numbers come from real runs and real reports. No placeholder charts.
- **Live updates:** polling every few seconds first; SSE only if polling feels slow.
- **API types:** mirror FastAPI's OpenAPI schema; avoid `any`.
- **Security notes:** the dashboard has no login (local demo). State this in the README limitations and roadmap.
- **Demo tooling:** the fault panel talks to the fault controller with its API key from env, never from browser code committed to git. Proxy it through IncidentPilot or a dev-only setting.
- **Styling:** simple and consistent, no emojis, readable status colours with text labels, not colour alone.
- **README tone:** short and factual, in line with `docs/CODING_STANDARDS.md`. Limitations stated plainly: one small
  app, synthetic faults on real code, no human coordination aspects, results "on our benchmark".
- **Evaluation view:** shows the baseline and ablation table with intervals, not only the full agent's score.
- **Other platforms:** the README says `tasks.ps1` runs under PowerShell 7 (`pwsh`) on macOS and Linux.
- **IMPORTANT (owner, 2026-12-30): anything put to the owner for review** (label values, thresholds, wording,
  tables, design choices) is first cross-checked blind by models from at least two other families: not the
  family that wrote it and not the agent's own (OpenAI). The reviewers do not see the draft; their answers and
  the prompt are saved next to the item, and the owner sees draft and reviews side by side and decides
  (example: `scripts/severity_crosscheck.py`, decision 70).

## Tasks
### 8.1 Prompt — Dashboard
> Read AGENTS.md, docs/MASTER_PROMPT.md, STATUS.md and this file. In `frontend/` build a React +
> TypeScript + Vite + Tailwind app (TanStack Query for API state) with five views: Command Center
> (service health + active incidents), Incident Timeline (agent steps, tool calls, evidence with citations),
> Approval Center (approve/reject/revise with full context and risk), Knowledge & Memory (retrieved and
> stored resolutions), Evaluation (latest report metrics). Live updates via polling or SSE from FastAPI.
> All numbers come from real runs. Add a dockerized build to compose.

### 8.2 Prompt — Demo control and docs
> Add an admin "Inject fault" panel that calls the fault controller (clearly labelled as demo tooling).
> Write the README: problem, architecture diagram (Mermaid), quick start, demo script, evaluation results with
> the baseline table, label validation, safety design, limitations, and production roadmap (auth, real monitoring integrations, shadow mode,
> security review). Add `scripts/demo.ps1` that resets the stack to a healthy baseline.

### 8.3 Demo recording (owner)
Record 5–8 minutes: healthy app → inject a latency-group fault (for example `db_connection_leak`) → alert → agents investigate (show Langfuse
trace, including the causes it ruled out) → approval → recovery verified → evaluation dashboard with baselines →
closing slide on business value.

## Tests
- Component tests for the approval form (approve, reject, revise, expired).
- Type check and ESLint pass in CI.
- Each view loaded in a real browser with the Playwright MCP: no console errors, data visible, approval round trip works.
- `demo.ps1` run twice leaves the stack healthy.

## Risks
- **Scope creep in UI:** build views in the listed order; stop at "clear and correct", not "beautiful".
- **Stale or fake data:** use the real API from day one; seed nothing in the browser.
- **Demo fragility:** rehearse twice; keep a recorded fallback and a reset script.
- **Secrets in the frontend:** no API keys in client code or the repo.

## Success criteria (all must be true to close the phase)
- Fresh clone + README steps reproduce the demo; video recorded; repo ready to share on GitHub.

## Checklist
- [ ] Read AGENTS.md, MASTER_PROMPT.md, STATUS.md; confirm Phase 7 is closed
- [ ] 8.1 React + TS + Vite + Tailwind scaffold, strict TS, ESLint
- [ ] 8.1b Command Center view
- [ ] 8.1c Incident Timeline view
- [ ] 8.1d Approval Center view
- [ ] 8.1e Knowledge & Memory view
- [ ] 8.1f Evaluation view
- [ ] 8.1g Every view verified in the browser with Playwright MCP
- [ ] 8.1h Frontend container in compose
- [ ] 8.2 Admin fault-injection panel (labelled demo tooling)
- [ ] 8.2b README with Mermaid diagram, quick start, baseline table, label validation, safety, limitations, roadmap
- [ ] 8.2c `scripts/demo.ps1` resets to healthy baseline
- [ ] 8.3 Demo video recorded (5–8 min)
- [ ] Fresh clone reproduces the demo from README
- [ ] `.\tasks.ps1 check` passes; STATUS.md updated; one-line log entry added

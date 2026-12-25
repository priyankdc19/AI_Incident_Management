# Diagrams

Flowcharts and explanatory diagrams for IncidentPilot AI, one file per phase. They are written in
[Mermaid](https://mermaid.js.org/), which GitHub draws directly on the page, so nothing needs to be installed to
read them; the text form can be reviewed and changed like code.

| File | What it shows | Status |
|---|---|---|
| [00_system_overview.md](00_system_overview.md) | The two systems, every service and port, an incident end to end, who may read what, the phase roadmap | built |
| [01_demo_app.md](01_demo_app.md) | Phase 1: the demo financial app, request handling and load shedding, the worker, metrics, logs and alerts | built |
| [02_fault_injection.md](02_fault_injection.md) | Phase 2: the fault controller, a fault run's life, noise and decoys, the inject-fix-recover check, database roles | built |
| [03_datasets.md](03_datasets.md) | Phase 3: one campaign run, what a bundle holds, the splits, history reports, the model comparison, the release | built |
| [04_mcp_rag.md](04_mcp_rag.md) | Phase 4: MCP servers in live and replay mode, untrusted text, runbooks, the knowledge index, agentic retrieval | built |
| [05_agents_workflow.md](05_agents_workflow.md) | Phase 5: model access, the incident state, the LangGraph workflow, checkpoints and resume, what each agent sees, the investigation loop, the API, long-term memory | built |
| [06_harness_hitl.md](06_harness_hitl.md) | Phase 6: the harness around every tool call, approval states, execute and verify, pause and resume | in progress (6.1 built) |
| [07_evaluation.md](07_evaluation.md) | Phase 7: the offline evaluation runner, baselines and ablations, tracing | planned |
| [08_dashboard.md](08_dashboard.md) | Phase 8: the React dashboard and the demo | planned |
| [09_improvement_agent.md](09_improvement_agent.md) | Phase 9 (optional): the improvement loop and its gates | planned |

## Conventions

- **Built** diagrams describe code that exists and was checked; each names the files or decisions it rests on.
- **Planned** diagrams are drawn from the phase plan (`docs/prompts/PHASE_*.md`) and are marked as such. They are
  redrawn when the phase is built, and differences from the plan are noted.
- Each phase's diagrams are updated with its tasks, in the same commit as the code.
- Colours: green = built, grey dashed = planned, red = a safety boundary (approval, ground truth, Docker socket).

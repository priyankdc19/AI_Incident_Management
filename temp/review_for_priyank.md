# Review of IncidentPilot AI

Date: 2026-12-17. State reviewed: commit `bb830f8`, with Phase 0 complete and Phase 1 not started.

## Summary

Right now the project is about 90% plans and 10% code. The plans are better than most portfolio projects.
Whether it ends up good depends on two things the plans haven't settled yet: whether the benchmark is hard
enough to mean anything, and whether the scope fits the available time and a 16 GB laptop.

## What's strong

- **The safety design is the best part.** Approvals are bound to the incident, the action, its parameters and
  the proposal version. They expire and can't be reused. The remediation server checks the approval token itself
  instead of trusting the agent. There are tests for missing, expired, rejected, mismatched and reused approvals.
  Many production systems don't go this far, and it's what an experienced reviewer will notice first.
- **The evaluation is honest.** The answers are hidden from the agents by database permissions, not just by
  convention. The test split is frozen and run once. Results are labelled "on our benchmark", and approval
  compliance must be 100%. Most agent demos show a few hand-picked successes; this measures accuracy.
- **The framework choices are sensible.** LangGraph handles orchestration, the approval pause and resuming after
  a restart. LangChain is used only as thin adapters, so the project avoids black-box agent executors.
- **The way it's being built is itself worth showing.** `AGENTS.md`, phase files with checklists, a decisions
  log, `STATUS.md` and the `tasks.ps1 check` gate show how to run an AI-assisted build. Mention this in the README
  or in interviews.
- **The code so far is small, typed and tested.** It passes mypy strict, tests are mocked properly, and errors
  never include the API key.

## Weaknesses, most important first

1. **The benchmark may be too easy.** There are only three fault types (`api_down`, `db_pool_exhaustion`,
   `batch_failure`), and each has a distinctive alert. An agent could guess the cause from the alert name alone,
   without investigating, and score close to 100% root-cause accuracy. That would prove nothing. Add:
   - more fault types, around 6 to 8, including some with similar symptoms (for example, slow responses caused
     by the DB pool versus by a slow query or the CPU);
   - misleading signals, such as an unrelated deployment or log noise;
   - at least one fault where the obvious fix is the wrong one.
2. **The change history could give the answer away.** In Phase 2, each injected fault writes a change event,
   which agents read through `get_recent_changes`. If an event shows up exactly when a fault starts and names the
   setting that broke, the agent just reads the answer. Add routine change events that have nothing to do with
   the fault, and sometimes leave out the fault's own event.
3. **The same kind of model writes the test data and solves it.** If an LLM generates the past incidents and a
   similar LLM diagnoses them, they share wording and habits, which inflates scores. Write a small set of cases by
   hand, or score mainly on live injected faults.
4. **The scope is large for one person on 16 GB.** The plan includes Prometheus, Alertmanager, Loki, Grafana,
   Langfuse, Qdrant, Postgres, three MCP servers plus a third-party one, a React app, and the evaluation. Docker
   Desktop on Windows, a browser and an editor all compete with the 8 GB budget. Drop Grafana, since the dashboard
   and Langfuse cover it. Make sure the full alert → fix → recovered loop works end to end before building the
   dashboard.
5. **The restart action needs a decision.** Restarting the API container usually means giving the remediation
   server access to the Docker socket, which is effectively root on the host. Record how it will be limited in
   `DECISIONS.md` before Phase 4. Options include a small allowlisted proxy, or letting the fault controller
   perform the restart.
6. **Minor points:**
   - The same rules are repeated in `AGENTS.md`, `SPEC.md` and `MASTER_PROMPT.md`, so the copies may drift apart.
   - `tasks.ps1` is Windows-focused, while public reviewers mostly use Mac or Linux.
   - There's no GitHub Actions CI yet. It's cheap to add now, and a green check on a public repo helps.
   - `llm.py` will be replaced by the LangChain adapters in Phase 5, which is fine, just a small amount of
     throwaway code.

## Scores

| Area | Score |
|---|---|
| Concept and fit as a portfolio project | 8.5/10 |
| Design and docs | 8/10 |
| Code so far | Too early to judge; what exists is clean |
| Risk of the benchmark being unconvincing | High unless weaknesses 1 to 3 are fixed |
| Risk of not finishing everything | Medium-high; cut scope as in weakness 4 |

## Main recommendation

Plan the fault set and the misleading signals before Phase 2. If the agent clearly investigates to find the
cause rather than recognising the alert, the project stands out. If it doesn't, it looks like an elaborate demo
of a lookup table.

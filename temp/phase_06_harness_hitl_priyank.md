# Phase 6 reading summary: harness and human approval (for Priyank)

Current state (2026-12-25): **6.1 done.** Updated after every task.

## What Phase 6 is for
Phase 5 made the agents work. Phase 6 makes them safe to run against a real system: they can only do what they
are allowed to, they stop at limits, everything they do is written to a log nobody can edit, and no fix runs
without a person approving that exact fix. It also adds pause and resume: an incident that stops for any reason
(the model is down, a limit is reached, it is waiting for approval, the laptop restarts) continues later from
its last saved step instead of failing (decision 51).

## The harness
"Harness" is the layer every tool call passes through. In order: is this step allowed this tool; are the
arguments valid; is the incident within its step and cost limits; call with a timeout; retry only temporary
errors; cut oversized results; flag text that looks like instructions; write the audit record.

## 6.1 Which step may use which tool
Each step of the workflow has a list of tools it may call, by name:
- investigation and verification: the ten read-only tools (metrics, logs, configuration, database activity,
  recent changes);
- remediation: only `list_actions`, to read the catalog of fixes;
- the execution step (built in 6.2): only `execute_action`, the one tool that changes anything;
- triage, knowledge and diagnosis: no tools.

Before this task the lists only decided which tools the model was shown; the code would still have run any tool
it was asked for. Now each agent goes through a gate that refuses anything not on its list before it reaches a
server. The lists name tools, not servers, because the remediation server has both the harmless `list_actions`
and the dangerous `execute_action`. A tool someone adds to a server later is refused until it is put on a list,
and a test checks the lists against the tools the servers really offer.

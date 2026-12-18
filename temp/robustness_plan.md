# Making IncidentPilot robust: how to fix the weaknesses in the review

Date: 2026-12-18. Follows `temp/review_for_priyank.md`. This is a proposal; nothing in the repo has been changed yet.

## 0. Honest framing first

**Can you build a genuine benchmark without incident-handling experience?** Yes, but not by writing incidents.
Your plan doesn't need you to write them. It needs a different source of truth. The reasoning:

- **Where the answer key comes from.** You wrote the fault controller, so you know exactly what you broke.
  The label is true because you injected that fault, not because an expert judged it. Expertise matters when
  you label historical incidents someone else had. It doesn't when you cause the incident yourself.
- **Where the evidence comes from.** Metrics, logs and database state should be produced by the real demo app
  while it is actually broken. Don't have an LLM write them. Real telemetry is what keeps an LLM-written
  dataset from becoming an LLM grading itself.
- **What LLMs are for.** Cheap models such as DeepSeek or Qwen on OpenRouter are good for brainstorming
  faults, writing runbooks, and turning recorded real runs into readable "historical incident reports" for RAG.
  Keep them away from the evidence and the answers.

Your biggest asset is that the faults are real. The plan below is built on that, and it's how serious research
benchmarks are built too:

- **AIOpsLab (Microsoft)** injects faults into running microservices and evaluates agents on detection,
  localization, root-cause diagnosis and mitigation.
- **ITBench (IBM, ICML 2025)** has SRE scenarios based on real incidents. State-of-the-art agents resolved
  only about 11 to 14% of them.
- **RCAEval** contains 735 failure cases with recorded metrics, logs and traces.

One finding is a direct warning for this project. A critical study of RCAEval reports that a "telemetry-blind"
baseline, which never looks at the data, scored far above random, around 0.49 Avg@5. Benchmarks that look
rigorous can still be partly lookup tables, which is the risk the review raised. I haven't verified that study
beyond its arXiv listing, so check it before citing it. Sources are at the end.

**What this project still can't claim, even after these fixes:**
- It's one small app, not a distributed production system.
- It doesn't cover the human side of incidents: coordination, communication, pressure.
- The faults are synthetic, even though they run on real code.
- Results hold "on our benchmark" only.

That's fine. Say it plainly in the README. Reviewers trust a stated limitation more than an inflated claim.

## 1. Learn just enough domain knowledge (about 4 to 6 hours)

You don't need incident-handling job experience. You need the vocabulary SREs use to reason about failures.
Read these, all free:

1. **Google SRE book**, chapters "Monitoring Distributed Systems", "Effective Troubleshooting" and "Postmortem
   Culture" (sre.google/books). They teach the four golden signals: latency, traffic, errors, saturation.
2. **The RED method** (Rate, Errors, Duration) for services and **the USE method** (Utilization, Saturation,
   Errors) for resources, by Brendan Gregg. One short article each.
3. **Fault catalogs from chaos-engineering tools:** Chaos Mesh, LitmusChaos and Gremlin. Their lists of
   experiment types are a ready-made answer to "what can go wrong".
4. **Real postmortems** from the public `danluu/post-mortems` collection on GitHub. Skim 15 to 20 of them for
   patterns, such as a bad config push, an exhausted connection pool, a slow dependency, a lock, or a full queue.

The point isn't to become an expert. It's to make the fault catalog and runbooks sound like the real thing, and
to be able to explain your choices in an interview.

## 2. Weakness 1: the benchmark is too easy

### 2.1 Use symptom-based alerts, never cause-based ones

This is the most important change, and it's also standard SRE practice. Alerts describe what users feel, not
why it's happening.

| Alert (symptom) | Fires when |
|---|---|
| `ApiHighErrorRate` | 5xx rate above a threshold |
| `ApiHighLatency` | p95 latency above a threshold |
| `ApiUnavailable` | health check failing |
| `JobBacklogGrowing` | queue depth rising for N minutes |
| `JobFailureRate` | failed jobs above a threshold |
| `ReconciliationMismatch` | data-quality check failing |

There must never be an alert named `DbPoolExhausted`. If the alert names the cause, the benchmark is a lookup.

### 2.2 Grow the catalog to about 12 faults, grouped so several share each symptom

Use a story fitting a financial app. The API serves accounts and transactions. A worker runs settlement and
reconciliation jobs. The API calls an external FX-rate provider, which is a tiny stub service you control.

| # | Fault | How it's injected | Main symptom | Correct fix | Tempting wrong fix |
|---|---|---|---|---|---|
| 1 | `api_down` | stop API container | `ApiUnavailable` | restart API | none |
| 2 | `db_pool_too_small` | set pool size to 1 to 2 by config | latency, timeouts | restore pool size | restart API (helps briefly) |
| 3 | `db_connection_leak` | turn on a code path that doesn't return connections | latency, timeouts, slowly worse | restart API, then disable the leaking flag | raise pool size (delays it, doesn't fix it) |
| 4 | `missing_index` | drop an index on `transactions` | latency on one endpoint only | recreate index | raise pool size |
| 5 | `lock_contention` | controller holds a long transaction locking rows | write timeouts, reads fine | end the blocking session (allowlisted) | restart API |
| 6 | `fx_provider_slow` | stub adds 3 to 8 s delay | latency on quote endpoints | turn on the cached-rate fallback flag | any DB fix |
| 7 | `fx_provider_errors` | stub returns 503 at some rate | 5xx on quote endpoints | turn on fallback flag | restart API |
| 8 | `bad_feature_flag` | turn on a buggy code path, e.g. one currency fails | 5xx on one endpoint | roll back the flag | restart API |
| 9 | `worker_bad_config` | invalid worker config (your current `batch_failure`) | `JobFailureRate` | restore last good config | restart worker |
| 10 | `worker_paused` | concurrency set to 0 | `JobBacklogGrowing`, no errors at all | restore concurrency | restart worker (no effect) |
| 11 | `bad_input_batch` | feed rows with invalid amounts | `ReconciliationMismatch` | **no safe automatic fix: escalate** | any action |
| 12 | `transient_spike` | short load burst that recovers on its own | latency alert that clears | **no action: monitor and close** | any action |

Why this works:
- Faults 2 to 6 all show up as `ApiHighLatency` or timeouts. The agent can only tell them apart from specific
  evidence:
  - active connections and wait events (`pg_stat_activity`);
  - lock waits (`pg_locks`);
  - which endpoints are slow;
  - how long calls to the FX provider take;
  - whether the problem grows gradually or appeared suddenly.

  That's diagnosis, not lookup.
- Faults 11 and 12 test whether the agent knows when **not** to act. Real SREs value that, and almost every
  demo leaves it out.
- The "tempting wrong fix" column produces your "the obvious fix is wrong" cases automatically.

All of these are reversible, cheap on memory, and can be injected by config, flags, SQL or the FX stub. That
keeps the fault controller simple. You can start with 8 and add the rest later.

### 2.3 Prove each label works: the inject–fix–recover check

This replaces expert judgment. For every fault, write an automated test in the fault controller:

1. Inject the fault and confirm the expected alert fires.
2. Apply the **correct** fix and confirm the system recovers.
3. Inject again, apply the **tempting wrong** fix, and confirm the system does **not** recover, or recovers
   only briefly.

If step 3 does recover, the two causes can't actually be told apart, so merge them or change the fault. Every
label in the benchmark is then backed by an experiment, not by anyone's opinion. Put this in the README. It's
your answer to "how do you know your labels are right?"

### 2.4 Vary every run

For each run, randomize the following from a recorded seed:
- the fault's strength (pool size 1 or 2, FX delay 3 to 8 s, leak rate);
- the traffic pattern;
- when the fault starts;
- the background noise (see section 3).

The same fault then never looks the same twice.

### 2.5 Add three agent tools that make discrimination possible

The current tool list (`get_service_metrics`, `search_logs`, ...) can't separate faults 2 to 6. Add these, all
read-only, all over MCP:
- `get_db_activity`: connection counts by state, top wait events, blocked sessions and how long they've waited.
- `get_endpoint_breakdown`: latency and error rate per endpoint.
- `get_dependency_health`: latency and error rate of calls to the FX provider.

These are the tools a real engineer would open. Having them also makes tool-selection accuracy a meaningful
metric.

## 3. Weakness 2: the change history gives the answer away

1. **Background noise generator.** This is a small process in the fault controller. It writes realistic routine
   change events every few minutes, such as:
   - "deployed reporting-service v1.4.2";
   - "rotated TLS cert";
   - "scaled worker replicas";
   - "updated rate-limit config".

   It also emits a steady level of harmless warning logs, plus the occasional retried error.
2. **The fault's own change event is uncertain.**
   - Config faults (2, 8, 9, 10) record a change event about 60% of the time, worded neutrally, e.g. "config
     update: api settings".
   - The other 40% are "out-of-band" changes with no record, which also happens in reality.
   - Faults from outside the app (5, 6, 7, 11) never record a change event.
3. **Decoys.** About 30% of runs get a harmless change event 1 to 5 minutes before the fault starts, so "blame
   the last change" is wrong a lot of the time.
4. **Measure it.** One of the baselines in section 5 is "blame the most recent change". If it scores high, there
   isn't enough noise yet.

## 4. Weakness 3: the same kind of model writes the data and solves it

### 4.1 Build the evaluation dataset from recorded real runs, not LLM-written incidents

Replace the LLM-written dev, validation and test incidents with a **fault campaign**:

1. A campaign script loops over fault × parameter variant × noise seed.
2. Each run:
   - start traffic;
   - inject the fault;
   - wait for the alert;
   - **record a snapshot of everything the agent's tools would return** over the relevant time window
     (metrics, logs, change events, DB activity, endpoint and dependency stats);
   - revert;
   - wait until the system is healthy again.
3. Save the snapshot as a "replay bundle", which is just JSON files. Keep the label separately in the
   `ground_truth` schema or a separate labels file the agents can't read.
4. Offline evaluation runs the agent against a **replay MCP server** that serves the recorded bundle. This
   already appears in your Phase 7 plan.

The evidence is now real system behaviour, and no LLM wrote any of it. Generator bias no longer applies to the
part that's evaluated.

**Cost in time, honestly:** a run takes about 4 to 6 minutes (inject, alert delay, capture, revert, settle).
About 200 runs therefore take roughly 15 to 20 hours of machine time. Run them unattended overnight in batches
over 2 to 3 nights. Reduce alert `for:` durations and the Prometheus scrape interval in the campaign profile to
speed it up. Measure one run before planning the rest.

### 4.2 Suggested sizes and splits

| Split | Runs | Built from |
|---|---|---|
| History (only RAG source of past incidents) | about 80 | faults 1 to 10, seeds A |
| Dev (for tuning prompts) | about 60 | faults 1 to 12, seeds B |
| Validation | about 40 | faults 1 to 12, seeds C |
| Test (frozen, run once) | about 60 | faults 1 to 12, seeds D, plus a **held-out fault** |

- **Split by seed** so no recorded run appears in two splits.
- **Hold out one or two fault types entirely,** for example `lock_contention`. Don't put them in history,
  runbooks, dev or validation. Report test accuracy on them **separately**. It shows whether the agent can
  reason about something new or only recognize what it has seen. Expect the number to be low, and report it
  anyway.
- **Make the test split larger than 30.** With 30 cases, a 70% score has an uncertainty of about plus or minus
  16 points. Replays cost almost nothing to add, so 60 or more is worth it.

### 4.3 Where to use OpenRouter LLMs, and the rules

| Job | Good model choice | Guardrail |
|---|---|---|
| Brainstorm more faults from chaos catalogs and postmortems | a strong, cheap model, e.g. DeepSeek | every idea must pass the inject–fix–recover check (section 2.3) before it counts |
| Write runbooks, one per **symptom**, as diagnostic decision trees | a different family from the agent's model | a second model reviews each one for leaks (e.g. "if `ApiHighLatency` then it's always the pool"); every step must name a tool that exists |
| Turn history runs into readable incident reports for RAG | any cheap model | generated **only** from recorded evidence plus the label of a **history-split** run; never from dev, validation or test runs |
| Write noise text (change descriptions, harmless log lines) | any cheap model | write it once, review it, freeze it in the repo |
| Grade report quality (LLM judge) | a different family from both the agent and the generator | use for report wording only; accuracy is scored by exact label match, never by a judge |

General rules:
- **Use a different model family to generate and to solve.** The agent runs on an OpenAI model, so generate with
  DeepSeek or Qwen. It reduces shared habits, though it doesn't remove them.
- **Pin the generator model ID and prompt** in the repo, and store generated files, so the dataset can be
  rebuilt the same way.
- **Check the current OpenRouter model list and prices yourself.** I can't verify what's on offer or what it
  costs today. Do a 10-item pilot and measure cost before a bulk run.
- **You don't need expertise to review generated content.** You check structure, not domain truth. Does the
  runbook refer to real tools? Does it avoid naming a cause from the alert alone? Does the report quote evidence
  that is actually in the bundle? Script these checks where possible.

## 5. Prove it isn't a lookup: baselines and ablations

This is what makes the result convincing. Run all of the following on the same validation and test cases:

| System | What it shows |
|---|---|
| **Majority class:** always predict the most common cause for that alert | floor for alert-only guessing |
| **Alert-name lookup:** best fixed mapping from alert to cause, learned on dev | the "lookup table" score, the number to beat by a clear margin |
| **Blame latest change** | whether change history leaks the answer |
| **LLM, alert only, no tools** | how much is guessed from the prompt |
| **Agent without RAG** | what retrieval adds |
| **Agent without the three new tools** (section 2.5) | whether those tools carry the diagnosis |
| **Full agent** | the result |

How to read it: if the full agent isn't clearly above the alert-name lookup on faults 2 to 6, the benchmark is
still too easy and needs more symptom overlap. If it is clearly above, you have evidence that it investigates.
**Publish this table in the README whatever the numbers are.**

Also:
- **Run each case 3 times** and report the mean and spread. LLM output varies between runs.
- **Report 95% confidence intervals** (the Wilson interval for accuracy).
- **Report results per fault and per confusable group**, not only an overall average.
- **Check evidence grounding automatically:** does the diagnosis cite at least one item that actually tells the
  faults apart? For example, `blocked_sessions > 0` for `lock_contention`. This can be a rule per fault, written
  once.

## 6. Weakness 4: scope and memory

- **Drop Grafana.** The dashboard and Langfuse cover it.
- **Finish one complete path first.** Order of work:
  1. demo app;
  2. 3 faults;
  3. alerts;
  4. a minimal agent graph with the approval step;
  5. one fix;
  6. verification.

  Make that work end to end, then widen to 12 faults, the campaign, RAG, evaluation and dashboard.
- **Keep the FX stub and load generator tiny.** Use plain FastAPI and an asyncio httpx script, not Locust.
- **Add a "campaign profile"** that stops the dashboard and other non-essential services during overnight runs.
- **Loki is optional.** If memory is tight, the logs tool can read the demo app's JSON log files directly. Record
  that in `DECISIONS.md` if you do it.

## 7. Weakness 5: restarting containers safely

Don't give the remediation MCP server the Docker socket. Instead:
- Most fixes become **admin API calls on the demo app**, protected by an internal key and limited to the action
  catalog:
  - set pool size;
  - toggle a flag;
  - restore config;
  - set concurrency;
  - recreate index;
  - end a session whose `application_name` is the demo app's.
- **Restarts** go to a small endpoint on the fault controller, or to a socket proxy that only allows `restart` on
  two named containers. Check that the proxy option still works that way before relying on it.
- Record the choice in `DECISIONS.md`. Mention it in the README security section. It's a good interview talking
  point.

## 8. Minor items

- **One source for the rules.** `AGENTS.md` holds them; `SPEC.md` and `MASTER_PROMPT.md` link to it instead of
  repeating them.
- **CI:** a GitHub Actions workflow running ruff, mypy and pytest on push. That's about 20 lines; add it in
  Phase 1.
- **Other platforms:** state in the README that `tasks.ps1` runs under PowerShell 7 (`pwsh`) on Mac and Linux, or
  add a short equivalent table of commands.

## 9. What to change in the phase plans

| Phase | Change |
|---|---|
| 1 Demo app | Add the FX stub service, feature flags, the leak-able connection code path, the job queue with a concurrency setting, an admin API for catalog actions, and a load generator with a varying traffic pattern. Add CI. |
| 2 Faults | 8 faults first, 12 later; symptom-based alert rules; noise generator and decoy changes; inject–fix–recover test per fault; restart path without the Docker socket. New `docs/FAULTS.md` with the table from section 2.2. |
| 3 Datasets | Replace LLM-written incidents with the campaign and replay bundles; seed-based splits plus held-out fault; LLM use limited to runbooks, history reports and noise text, under the rules in section 4.3. |
| 4 MCP and RAG | Add `get_db_activity`, `get_endpoint_breakdown`, `get_dependency_health`; runbooks indexed per symptom; history reports from the history split only. |
| 5 Agents | Diagnosis must list the alternative causes it ruled out, with the evidence used; low confidence leads to escalation. |
| 6 Harness | Admin-API remediation, no Docker socket; "no action" and "escalate" are valid, scored outcomes. |
| 7 Evaluation | Baselines and ablation table, 3 repeats, confidence intervals, per-fault results, separate held-out-fault score, grounding check. |
| 8 Dashboard and demo | README shows the baseline table and limitations honestly. Remove Grafana from the stack. |

Each change also needs updates to `docs/SPEC.md` (sections 5.3, 5.4 and 8) and new `docs/DECISIONS.md` entries:
- symptom-based alerts;
- recorded-replay datasets;
- generator model different from the solver model;
- no Docker socket;
- Grafana dropped.

## 10. Risks that remain, honestly

- **The agent may score low on the confusable group.** That's an honest, interesting result, not a failure.
  ITBench's best agents solve under 15%. Report it and show the reasoning traces.
- **Campaign runs may be flaky on Windows and Docker Desktop.** Alerts may fire late, and reverts may not always
  settle. Build "wait until healthy" checks and a retry, and discard runs that never reached a clean state.
  Record how many runs were discarded.
- **Generated runbooks may still nudge the agent toward an answer.** The leak review lowers this risk; it doesn't
  remove it. The held-out fault score and the "no RAG" ablation would show it.
- **Time.** This adds roughly 1 to 2 weeks of evenings, mostly in Phases 1 to 3, plus overnight campaign runs.
  It's the part that changes the project from a demo into a benchmark, so I think it's worth it. If time runs
  short, cut the dashboard polish, not this.

## Sources

- [AIOpsLab paper (arXiv 2501.06706)](https://arxiv.org/html/2501.06706v1)
- [AIOpsLab blog, Microsoft Research](https://www.microsoft.com/en-us/research/blog/aiopslab-building-ai-agents-for-autonomous-clouds/)
- [ITBench paper (arXiv 2502.05352)](https://arxiv.org/abs/2502.05352)
- [ITBench on GitHub](https://github.com/itbench-hub/ITBench)
- [IBM Research blog on ITBench](https://www.research.ibm.com/blog/it-agent-benchmark)
- [RCAEval paper (arXiv 2412.17015)](https://arxiv.org/abs/2412.17015)
- [Critical study of RCAEval baselines (arXiv 2609.27069), not verified](https://arxiv.org/pdf/2609.27069)

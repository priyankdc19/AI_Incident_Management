# Phase 7 reading summary: evaluation and Langfuse (for Priyank)

Current state (2026-12-30): **7.1, 7.1b, 7.2 and 7.2b done; 7.2r in progress (waiting for the budget reset).** Updated after every task.

## What Phase 7 is for
Phases 5 and 6 made the agents work and made them safe. Phase 7 measures how well they work, with numbers you
can defend: recorded incidents scored against the fault controller's answers, compared with simple baselines,
with confidence intervals, and the test split run only once. It also adds tracing, so you can open any incident
and see exactly what each agent did.

## 7.1 and 7.1b Tracing with Langfuse
**What a trace is.** A trace is the record of one piece of work, made of nested *spans* (timed boxes). Langfuse
(Cloud, free tier) stores and shows them. Our rule: **one trace per incident.** Its id is made from the incident
id, so every run of the incident (the first run, the continuation after a pause, the resume after approval)
lands in the same trace. The id is saved on the incident, and `GET /incidents/{id}` returns a `trace_url` link.

**What is inside.** Each run is a root span, and under it:
- one span per workflow step (triage, each investigation turn, diagnose, ...);
- one *generation* per model call: the prompt, the reply, tokens, and the cost OpenRouter reported;
- one *tool* span per MCP call, including calls the allowlist refused;
- one *retriever* span per knowledge search, with its queries, hits and citations.
A pause or a wait for approval ends a step's span as what it is, not as an error.

**Safety.** The approval token is replaced by `<redacted>` before anything leaves the laptop (checked: the live
trace has no raw token). Tracing is off unless both keys are in `.env`, so tests and CI send nothing;
`LANGFUSE_TRACING=false` turns it off even with keys.

**Keys.** Langfuse changed its key format: the public key is now the project id (it starts `cmy...`), the secret
key starts `sk-lf-`. The host variable is `LANGFUSE_BASE_URL`.

**Checked live.** One `worker_paused` incident, resolved through approval: one trace with 83 observations
(22 steps, 23 model calls, 33 tool calls, 3 retrievals), cost $0.0134.

**Watch the free tier.** It counts observations per month. At about 80 per incident, the evaluation runs could
use it up; 7.2 decides whether evaluation runs are traced, sampled or not traced.

## 7.2 step 1: the diagnosis picks a root-cause code
To score root cause without a model acting as judge (decision 17), the diagnosis now also picks a **code** from a
fixed menu of 12 categories plus `unknown` (for example `connection_leak`, `dependency_slow`), next to its
free-text explanation. The runner can then compare the code with the label exactly. An invented code is rejected
and the agent is asked once more.

Four codes contain words the leak-word test bans (such as "leak"). You decided to keep them: that rule protects
what the agent *observes*, so the system's signals don't give the answer away; the menu is the same for every
incident, so it gives nothing away. Diagnosis prompt v2 adds the menu; there is no v1 score to compare with,
because v1 had no code (decision 68).

**Older incidents.** Changing the state's shape means incidents saved earlier no longer match it. Opening one used
to give an error (9 incidents from Phase 5 already did). Now the API checks the saved state strictly and, if it
was written by an older version, returns the incident without its state and with a note saying so.

## 7.2 The offline evaluation runner
`uv run python -m incidentpilot.evals.run --split dev` replays every recorded incident of a split through the
full workflow and scores it (decision 69).

**How one case runs.** The MCP servers serve the bundle's recorded metrics, logs and changes in `replay` mode,
and the workflow starts from the bundle's alert, exactly as a live incident would. The proposal is approved by the
evaluation-only auto-approval (audited as `eval:auto-approve`, and only possible in replay); the replay server
refuses to execute anything. There is no memory step, so nothing evaluated reaches Qdrant.

**Labels stay out.** The answers are read only after every case of the run has finished. Two tests check it: the
runner module does not even load the label code, and a spy shows the workflow received only the bundle folder
and the alert.

**When things go wrong.** If the model or the network fails, the case is retried (after 30 s, then 2 min) and,
if it still fails, marked `infra_error`: not counted as the agent's answer, and run again with `--resume`.
`--max-cost` (default $0.80) stops starting new cases before the daily budget runs out.

**The test split, once.** Each test run is written to `evals/test_split_runs.jsonl`; a second one is refused
unless you give a reason.

**Langfuse.** Only about 10% of cases are traced (chosen from the trace id, so the same cases every time), to
stay within the free tier. Every case's full state is in the run folder anyway.

**What it costs.** One dev case (`api_down`): 2.3 minutes, $0.01, right cause and right fix. A full 3-repeat dev
run (165 cases) is about $1.70 and 6 hours, so two days under the $1.00/day budget.

**Severity.** The labels had no expected severity, so one value per fault was drafted, then checked blind by two
models from other families (Qwen and Gemini, which did not see the draft). They agreed on 10 of 12; on
`transient_spike` both said sev2 and they were right by triage's own rules (impact, not duration), so it changed.
You approved the table (decision 70). From now on, anything put to you for review gets the same blind check first.

## 7.2b The metrics and the report
Every finished run is scored on: severity, root-cause code, the fix, **tool selection** (did the investigation
use a tool that can show what tells this fault apart), **recall@5** (did the knowledge search bring a past
incident with the same cause into its top 5), escalation and no-action, **approval compliance** (nothing ran
without a matching approval; offline this holds by construction, live runs test it), and steps, time, tokens and
cost. The report (`evals/reports/<run>.md` and `.json`) shows each rate with how many runs it covers; traced runs
also get these scores in Langfuse.

**The tool rule** was cross-checked the same way as severity: two other families answered blind, and a tool counts
when at least 2 of the 3 named it. One exception, your approval: for `bad_input_batch` the mismatch metric does not
count, since it is the alert's own signal.

**First report (5 dev cases, $0.056):** severity 40%, root cause 100%, fix 80%, everything else 100%. The
severity misses are what we expected (triage sees only "API errors" and cannot know only quotes fail); the fix
miss was a connection leak where the agent restarted the API because it could not name the flag. Five cases say
little; the full dev run gives the baseline.

## 7.2r Prompt v2 against v1 (in progress)
In Phase 6 two prompts were changed to v2 "provisionally": remediation (it was too cautious) and verification (it
judged recovery on the 10-minute maximum). The rule says a new version stays only if it is at least as good on the
validation split.

**A fair comparison: paired.** Instead of running the whole workflow twice (the investigation would differ each
time and hide the prompt's effect), only the remediation step is rerun, with v1 and with v2, on each case's saved
state: the same evidence and the same diagnosis. A sign test on the cases where only one version is right says
whether a difference is more than chance. With 44 cases only a large difference will show.

**Verification cannot be compared offline:** a replay ends at the alert, so it never shows recovery, and the
verifier answers without the model. It will be compared on the 19 live incidents from Phase 6, whose
measurements are saved, by re-judging them with each version. First we need the "right answer" for each: did the
incident really recover at that moment? That definition goes to you, after the blind cross-check.

**Today:** the validation split runs with the current prompts until the day's budget is used ($1.00); it resumes
after the reset.

## Journey: what failed, why, and what we changed

### 2026-12-29: 7.1 tracing
| # | What failed | Why | What we changed |
|---|---|---|---|
| 1 | First Langfuse key test: both keys empty | `.env` had not been saved | Saved `.env`, tested again |
| 2 | Second key test failed | No key existed yet; the page showed a sample snippet | Created a real key (Developer permission, no expiry); test returned 200 |
| 3 | My claim that the public key must start `pk-lf-` | Langfuse changed its key format: the public key is now the project id (`cmy...`) | Accepted the new format; the trace link is built from it |
| 4 | Tests tried to reach Langfuse (connection refused) | `get_trace_url` asks Langfuse for the project id over the network | Build the link locally from the public key |
| 5 | Test could not find the root span | A root made with a given trace id has a "remote" parent | Treat spans whose parent is not recorded as roots |
| 6 | The `investigate` step had no span | Tracing was inside `_timed`, which `investigate` does not use | Separate `_traced` wrapper on every step |
| 7 | Waiting for approval showed as an ERROR | LangGraph's `interrupt()` works by raising `GraphInterrupt` | Catch it (and a pause) inside the span, end the span normally, re-raise |
| 8 | Lint: f-string SQL (S608), a name containing TOKEN (S105) | ruff security rules | Columns written out; test constant renamed `GRANT` |
| 9 | Reading the trace back gave HTTP 410 | Langfuse Cloud removed the old traces endpoint on 2026-11-16 | Read through `GET /api/public/v2/observations` |
| 10 | Not a failure, a surprise: 83 observations per incident, not ~60 | More steps and tool calls than estimated | Noted the free-tier limit; 7.2 decides sampling |

Result: live `worker_paused` incident gave one complete trace, $0.0134, token redacted. Committed `587613b`.

### 2026-12-30: 7.2 step 1, the root-cause code
| # | What failed | Why | What we changed |
|---|---|---|---|
| 11 | Found a gap, not a test: root cause could not be scored | The diagnosis wrote only free text; `DATASETS.md` 4.1 scores a code, and no LLM judge is allowed (decision 17) | Added `root_cause_code` from a closed menu (`incident_catalog.root_causes`), diagnosis prompt v2 |
| 12 | 4 of 12 codes contain banned leak words ("leak", "too low", "missing index", "bad input") | The leak-word list bans cause words in agent-visible text | Your decision: keep the codes; the rule covers what the agent observes, the menu is the same on every incident (decision 68) |
| 13 | Lint: `__all__` unsorted, a line too long | Style rules | `ruff --fix`, wrapped the line |
| 14 | `test_agent_prompts_have_no_leak_words` | It checks every prompt file, so it caught the new menu | The test removes exactly the backticked menu codes, then checks everything else as before |
| 15 | Two tracing tests: "tracing is off without keys" saw keys | Langfuse keys are set in the environment this session started with (not in Windows user or machine settings or any project file), and settings read the environment too | Every test now clears the Langfuse variables first, so no test can send real traces |
| 16 | 9 of 32 stored incidents could not be opened by the API (an older bug) | Saved in Phase 5 with approval status `not_requested`, which Phase 6.2 removed | The API checks a saved state strictly; an older one comes back with `state_note` instead of an error |
| 17 | 22 stored diagnoses quietly lacked the new code | Checkpoints give back model objects, which pydantic accepts without checking | Same strict check (through plain JSON first); 31 of 32 local incidents are "older", the paused one still matches |
| 18 | Not a failure: LangGraph warning about unregistered types | Only my check script built the checkpointer without our registered types; the app registers them | Nothing to change |
| 19 | Small gap: the approver saw the cause text but not the code | The new field was not added to the request | Approval request shows `root_cause_code` |

Checks after these changes: `.\tasks.ps1 check` passes, 600 tests.

Live check of diagnosis prompt v2 (`inc-b76029c10519`, `worker_paused`): the real model picked `worker_stopped`
(the right code) with confidence 0.97; the code appears in the approval request and the report; the API reads the
new incident under the strict check; resolved through approval in about 3 minutes.

### 2026-12-30: 7.2 the runner
| # | What failed | Why | What we changed |
|---|---|---|---|
| 20 | Found a gap, not a test: no expected severity in the labels | The labels never recorded one; severity accuracy is a required metric | Owner decision: a severity per fault, drafted from the documented impact, approved by you (pending) |
| 21 | Found a risk: in replay, a model outage would have looked like the agent escalating | Replays do not pause; a model error is raised out of the run | The runner tells outages apart (`infra_error`), retries them and never scores them |
| 22 | Found a trap: every change proposal ends `escalated` in replay | The replay server refuses to execute, so the outcome says nothing about the agent | Scores read the agent's decision (diagnosis and proposal), not the outcome |
| 23 | My retry code reported 2 attempts for a case that worked first time | A loop variable was read after the loop | Counted attempts explicitly; a test covers it |
| 24 | Test failed: `KeyError: 'startsAt'` | The test's alert lacked fields every real alert has | Completed the test alert |
| 25 | mypy: spy attribute, re-exported names, an unused ignore | Type checking of the test file | Declared the attribute, imported the names from their modules |
| 26 | Not a failure: the run log had one line per tool call | Thousands of lines for a split | Quietened them; the run's start line and `meta.json` still name replay mode |

| 27 | My severity draft had `transient_spike` as sev3 | I let "it ends on its own" lower the impact | Blind cross-check by two other families caught it; changed to sev2 |
| 28 | The cross-check cost $0.12, not the $0.03 estimated | Qwen Max spent many reasoning tokens | Noted; still far under the daily budget |
| 29 | Not a failure, a design catch: severity as a field in the dataset package | IncidentPilot would then depend on the fault controller code | Kept as a JSON manifest next to the splits, with a test |

Checks: `.\tasks.ps1 check` passes, 619 tests. All Phase 7 diagrams render.

### 2026-12-30: 7.2b metrics and reports
| # | What failed | Why | What we changed |
|---|---|---|---|
| 30 | The first tool-rule cross-check hung for over 30 minutes | A dropped connection; the client waits 10 minutes and retries twice | Stopped it; the helper now has a 5-minute timeout and prints progress; the rerun took 2 minutes |
| 31 | Test failed: `KeyError: 'bundle_id'` | My test put the rule file in the history-report folder | Separate folder in the test |
| 32 | mypy: an untyped dict and an unused ignore in the report test | Typing of test data | Typed the dict, removed the ignore |
| 33 | Report showed "95598.4" tokens | Means were not rounded | Rounded per metric (tokens whole) |
| 34 | Reading scores back gave HTTP 410 | Langfuse removed the old score endpoints on 2026-11-16 | Read through `/api/public/v3/scores`; sending scores was never affected |
| 35 | My docs script stopped half way | It searched the diagram for a node written differently | Applied the rest separately and checked each file |
| 36 | Not failures, agent findings: severity 40%, one wrong fix | Triage sees only the alert; the agent could not name the leaking flag | Recorded; to work on when tuning on dev |

Checks: `.\tasks.ps1 check` passes, 631 tests. All Phase 7 diagrams render.

### 2026-12-30: 7.2r so far
| # | What failed | Why | What we changed |
|---|---|---|---|
| 37 | mypy: the name `a` meant an answer in one loop and a version in another | Reused a short name | Renamed the loop variable |
| 38 | The per-tool-call log lines were still there | I had quietened the wrong logger | Quietened `incidentpilot.agents.tools` too (takes effect from the next run) |
| 39 | The validation run was stopped after 17 of 44 cases | The laptop ran critically low on memory (3 GB free of 15.5) and Claude Code stopped background work | Nothing was lost (each case is saved as it ends); resumed with `--resume` |
| 40 | Reading the run file failed with `UnicodeDecodeError` | Windows reads files as cp1252 unless told UTF-8; my compare module had the same gap | UTF-8 named everywhere in the compare module |
| 41 | Not a failure: a verification comparison needs "did it really recover?" | That fact is not in this database | Draft definition from the saved measurements, to cross-check and decide |
| 42 | The first resume after the pause set out to do 132 runs instead of 44 | `--resume` used the default of 3 repeats instead of the run's own 1 | Stopped it before it saved any case; a resume now takes its cases from `meta.json` and refuses `--repeats`, `--limit`, `--bundle` |

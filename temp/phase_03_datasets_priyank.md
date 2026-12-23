# Phase 3 reading: fault campaign and datasets

Written 2026-12-19 at the start of Phase 3 and updated after each task. Current state (2026-12-21, 16:00): **3.1, 3.2 and the 3.3
validators done; the 3.4 full campaign is recording** (15 of 234 rows, no discards). The baseline validity check
and the test-split freeze wait for its bundles.

The file has two halves:

- **Part A, background.** The ideas Phase 3 rests on: what an evaluation dataset is, why labels must come from the
  system and not from a model, leakage, splits, the held-out fault, baselines, confidence intervals and replay.
  The phase file lists no outside reading, so this part explains the ideas directly, with pointers you can
  follow up.
- **Part B, what was built.** Each task: what exists now, how it works and why.

---

# Part A: background

## A1. What an evaluation dataset is for

An agent can look clever on the three incidents you tried by hand and fail on the fourth. An **evaluation
dataset** is a fixed set of cases with known answers, so "how good is it?" becomes a number you can compare
across versions: prompt v1 against v2, with RAG against without, the agent against a dumb baseline.

Three properties matter more than size:

1. **Correct answers.** If a label is wrong, every score built on it is wrong. That is why Phase 2 proved each
   fault's answer by experiment (inject, fix, recover).
2. **Realistic inputs.** The cases must look like what the agent meets in real use, or a good score means
   nothing.
3. **No shortcuts.** The answer must not be readable from the input by a trick, such as the alert name or a
   word in a log line. Otherwise you measure the trick, not the reasoning.

## A2. Ground truth "by construction"

Most AI datasets are labelled by people or by another model reading the input, and labellers make mistakes. Our
labels are **correct by construction**: the fault controller caused the incident, so it knows the cause with
certainty and writes it down at the moment of injection. Nobody has to guess afterwards.

The same idea explains the rule "LLMs never write evidence or labels". If an LLM wrote the evidence and another
LLM solved it, the evaluation would partly measure how well two models share habits (**circularity**). Recording
real telemetry from the real app removes that.

## A3. Leakage

**Leakage** is when information about the answer reaches the model through a path it should not have. Common
forms, and our guard against each:

| Form | Example | Guard |
|---|---|---|
| Label in the input | a log line says "missing index" | banned-word leakage test over every bundle |
| Identifier leak | the bundle contains the controller run id, which a tool could look up | separate random `bundle_id`; run id only in labels |
| Split leak | the same run, or a retry with the same seeds, appears in train and test | seed groups: retries stay in their plan row |
| Future leak | the bundle holds data from after the agent would have looked | nothing after `observed_at` is recorded |
| Shortcut leak | faults always happen at night, or always after one kind of change | shuffled plan order; decoys and noise changes |
| Tuning leak | you keep tweaking prompts until the test score is good | the test split is evaluated once, after tuning on validation |

Leakage is the most common reason published AI results do not hold up. Further reading: Kapoor and Narayanan,
"Leakage and the reproducibility crisis in machine-learning-based science" (2023).

## A4. Splits: history, dev, validation, test

The recorded runs are divided into four **splits**, each with one job:

- **history**: becomes the "past incidents" that RAG can retrieve. It is never scored.
- **dev**: for building and debugging; look at it as much as you like.
- **validation**: for decisions (prompt v1 or v2?). Using it often slowly overfits it, which is why test exists.
- **test**: run once at the end and frozen with a checksum, so it is an honest final measurement.

A **seed group** keeps related runs together. If a run fails and is retried with the same seeds, both attempts
belong to the same plan row and the same split, so a near-copy can never land in two splits.

## A5. The held-out fault

`lock_contention` appears only in test, and RAG has no history report about it. It answers a different question
from the other faults: **can the agent diagnose something it has never seen before**, using its tools alone, or
does it only match new incidents to old ones? Its results are reported separately.

## A6. Baselines and the validity check

A score means little on its own. "70% correct" could be impressive or could be what a one-line rule gets. So we
score simple **baselines** on the same cases:

- **majority class**: always answer the most common cause;
- **alert-name lookup**: map each alert name to its most common cause;
- **blame latest change**: whatever changed last is the cause.

These need no agent, so they run in Phase 3 as a **benchmark validity check**: on the latency and errors groups,
the alert-name and latest-change baselines must score at most 40%. If they score higher, the benchmark is too
easy (the answer can be looked up) and Phase 2 must add more overlap or noise.

## A7. Confidence intervals (Wilson)

With 55 dev cases, a score of 80% could easily be 70% or 88% on another 55 cases. A **confidence interval**
shows that range. The **Wilson interval** is the usual choice for a proportion with small samples: unlike the
simple "p ± 1.96·√(p(1−p)/n)" formula, it stays inside 0–100% and behaves well near 0% and 100%. Rule of thumb:
if two systems' intervals overlap a lot, do not claim one is better.

## A8. Record and replay

Running the live stack for every evaluation would take hours and give slightly different telemetry each time.
Instead, each fault run is **recorded** once into a **replay bundle**: the raw data every tool would have read.
In **replay mode** the tools read the bundle instead of Prometheus, Loki and Postgres, and compute the same output.
The agent cannot tell the difference, and every evaluation sees exactly the same evidence. This is how
record-and-replay testing works in many systems, and it is why the bundle must hold everything a tool reads.

---

# Part B: what was built

## B1. Task 3.1: the dataset design and the action catalog

### What was decided (`docs/DATASETS.md`)

- **One recorded run.** For each run the campaign waits until the stack is healthy, injects the fault, waits for
  the alert, and records the bundle as of **`observed_at` = webhook + 60 s**, the moment IncidentPilot would start
  reading its tools. Then it reverts and waits for recovery.
- **The bundle** holds what the tools would read at that moment:

  | Source | Window |
  |---|---|
  | the alert payload and alert states | at `observed_at` |
  | named metric queries | 30 minutes |
  | logs | 30 minutes |
  | change events | 2 hours |
  | config | at `observed_at` |
  | database activity samples | 10 minutes |
  | index list | at `observed_at` |

  There is nothing from after `observed_at`, and no label, seed or fault name.
- **Metrics as named queries.** Prometheus computes each named query (error ratio, p95 latency per endpoint,
  requests in flight and so on) while the run is recorded, and the bundle stores the result. The same list
  becomes the metrics tool's allowlist in Phase 4, so live and replay run identical PromQL. The alternative,
  storing raw samples and re-implementing PromQL in Python for replay, risks small differences between live
  and replay.
- **The label** sits in a separate file. It holds the fault, variant, seeds, a **root-cause code** (one of 12
  plain categories such as `connection_leak` or `dependency_slow`), the expected proposal and the timings.
- **Splits from a seeded plan**, fixed before recording:

  | Split | Runs |
  |---|---|
  | history | 77 |
  | dev | 55 |
  | validation | 44 |
  | test | 58, including 14 `lock_contention` |
  | **total** | **234** |

  Each regular fault gets 20 runs. The plan order is shuffled.
- **Discard rules**: no alert, wrong alert, no recovery, a data gap, which also catches laptop standby (new
  lesson from Phase 2), and a few more. If more than 15% of attempts are discarded, recording stops until the
  cause is fixed.

### The shared action catalog (`services/catalog`)

`incident_catalog.actions` is now the one place that defines the 10 actions IncidentPilot may propose. For each
action it holds:

- its **parameters, with bounds**. These may be stricter than the admin API's; for example, remediation can never
  set worker concurrency to 0.
- its **kind**: change, escalate or monitor;
- the **HTTP call** that executes it;
- the **rule for "this proposal matches the label"**. A concurrency limit of at least 16 counts as correct when
  the label says 32; everything else must match exactly.

It is a separate small package that depends only on pydantic. That way, the fault controller can use it without
pulling in agent or MCP libraries.

**It caught a real gap straight away.** The controller wrote each run's expected answer before applying the
fault, so the record exists even if the controller crashes mid-inject. For `lock_contention`, the answer
"terminate session `<pid>`" needs the pid of the blocking session, which only exists after apply. The old,
loose proposal type quietly stored `pid=None`; the catalog refused it. The expected answer is now filled in
right after apply. A run interrupted before that is reverted on restart and never becomes a label.

### Verified

- `.\tasks.ps1 check` passes, with tests for every catalog rule. One test checks the catalog bounds stay inside
  the admin API's, and one checks the restart allowlist matches the controller's.
- The stack was rebuilt with the new images. A live `worker_paused` run was fixed through the catalog's route.

---

## B2. Task 3.2: the campaign runner and the pilot

### What the runner does (`datasets/`, package `incident_datasets`)

`uv run python -m incident_datasets.campaign pilot|full` works through a fixed plan, one row per run. A plan
row is a fault, a seed, a noise seed and a split; the plan is generated from a fixed seed and saved to
`plan.jsonl`, so it is the same every time. Each attempt:

1. **Ready.** Waits until no alert is pending or firing and no fault is active, restarts background noise with
   the row's seed, then waits for 5 quiet minutes (decision 36).
2. **Inject.** Asks the fault controller to break the app.
3. **Fire.** The runner is the Alertmanager webhook (127.0.0.1:8000, where IncidentPilot will listen in
   Phase 5), so it gets the exact alert payload IncidentPilot would get.
4. **Record.** At `observed_at` (webhook + 60 s) it saves what the tools would see: the alert, config, schema,
   then 30 minutes of metrics and logs, 2 hours of change events and 10 minutes of database samples.
5. **Recover.** Reverts the fault and waits for every alert to clear.
6. **Check.** Discards the attempt on a scrape gap over 15 s, a load-generator pause, missing metrics or too
   few database samples. A discarded row is retried up to 3 times with the same seeds.
7. **Label.** Writes the answer from the fault controller's revert response to `labels/labels.jsonl`,
   separate from the bundle.

Every attempt goes to `campaign.jsonl`, so a stopped campaign resumes where it stopped.
`uv run python -m incident_datasets.report pilot` writes a report: per-fault table, time per run, discards
and a leakage scan of every accepted bundle (banned words plus the label's run id, seeds and cause text).

**Why a sampler for the database.** Postgres keeps no history of sessions; `pg_stat_activity` only shows
now. A background thread reads it every 10 s for the whole campaign, so a bundle can hold the 10 minutes
before `observed_at`. That is how a `lock_contention` bundle shows the blocking session.

### What the pilot found and changed

- **Logs were cut to 50 seconds.** The API writes one line per request (about 100 a second), so the planned
  "newest 5,000 lines" held only the last 50 s. The runner now pages Loki 5,000 lines at a time and keeps
  the whole 30 minutes, gzip-compressed (about 150k lines, 4-5 MB per bundle; decision 37).
- **`transient_spike` raised no alert, twice.** The fault controller's traffic burst used async httpx, which
  tops out near 150-300 requests/s on one core, so "+400/s" delivered +100-170/s. It now uses aiohttp, the
  same fix as the load generator (decision 38); the burst reaches +430/s and the alert fires in about 80 s.
- **Two runs lost to a dropped connection.** Docker Desktop's port forwarding now and then closes a kept-alive
  connection, and the runner treated it as an error. Read requests are now retried once; writes are not.
- **The recorded commit now says `-dirty`** when the code that ran has uncommitted changes.
- **A stuck database connection after the leak fault.** When `conn_reuse_v2` was switched off, a request
  already waiting for a connection got one right after the release and kept it, open in a transaction,
  until the API restarted. Six later pilot bundles showed it: a false clue pointing at a lock or a leak. The
  demo app now closes a connection it gets after reuse was switched off; two live leak-and-revert runs left
  nothing behind. The pilot bundles are not reused, so the full campaign starts clean.

### Pilot result (24 rows, 2 per fault)

- 28 attempts, 24 accepted, 4 discarded (2 spike before the fix, 2 dropped connections). Every bundle clean
  in the leakage scan.
- Time per run: median 529 s (about 9 minutes); worker and batch faults take up to 11 minutes because they
  clear slowly. Bundles are 5-10 MB, 157 MB for the pilot.
- Each fault's alert matched its expected alert set. `fx_provider_slow` fired the latency alert once and the
  error alert once, which is good: the alert name alone cannot tell the agent the cause.
- **Full campaign estimate:** 234 rows at about 9.2 minutes is about 36 hours, about 38 with retries, and about
  1.6 GB of bundles. Task 3.4 runs it in overnight batches; the runner resumes between batches.

### Verified

- `.\tasks.ps1 check` passes (270 tests), including tests for the plan, alert sets, discard checks, leak scan,
  webhook receiver and the read retry.
- The pilot itself, on the live stack, with the report in `datasets/output/pilot/report.md` (git-ignored).

---

## B3. Task 3.3: validators, baselines, quality report and freeze

### What exists now

- **Validators** (`incident_datasets.validators`). Each one returns a list of problems; empty means pass.
  - *schemas:* every label has a bundle with all 9 files and valid `bundle.json`, and every bundle has a label.
  - *splits:* every label matches its plan row; one bundle per row; no bundle id, seed or noise seed in two
    splits (the seed-group rule from A4).
  - *held-out fault:* `lock_contention` is flagged as held out and appears only in test (or the pilot).
  - *catalog:* every expected answer is a valid action from the shared catalog, with valid parameters.
  - *leakage:* no bundle contains a banned word or its own label's values (run id, seeds, cause sentence).
  - *history reports:* reports exist only for history bundles (checked once 3.4 writes them).
- **Baselines** (`incident_datasets.baselines`): majority class, alert-name lookup, blame latest change.
  Each reads only the bundle and guesses a root-cause code. Wilson intervals give the uncertainty.
- **Quality report** (`uv run python -m incident_datasets.quality pilot|full`): counts per fault and split,
  discards, validators, noise shares, baselines and the validity verdict.
- **Freeze** (`uv run python -m incident_datasets.freeze`): `manifests/splits.json` (bundle id to split) and
  `manifests/test_sha256.txt`, a fingerprint of every test file and label. If any byte of the test split
  changes, the fingerprint changes, so "we evaluated on the frozen test set" can be checked by anyone.

### The baseline lesson (decision 39)

A baseline is a deliberately dumb rule. The benchmark is only meaningful if dumb rules do badly on the hard
groups (at most 40%). My first version fitted each rule on the same cases it was scored on. On the pilot,
"blame latest change" then scored 79%. It was not clever: the text of the latest change is almost unique
per bundle, so the lookup simply remembered each answer. This is called **overfitting** or memorising.

The fix mirrors how IncidentPilot will work: the rules learn from the **history** split (what the agent's
knowledge base holds) and are scored on **dev** cases they have never seen. The pilot has no history split,
so it uses **leave-one-out**: each case is guessed from all the other cases. That is fair for lookups but
distorts the majority rule when every cause is equally common, so pilot numbers are informative only.

### Pilot result

- Every validator passes on the 24 pilot bundles.
- Noise is on target: a decoy change before 33% of incidents (target 30%), the fault's own neutral change
  event in 58% of the cases that can have one (target 60%).
- Leave-one-out on the pilot: alert-name lookup 33% overall (100% on the easy group, 0% on errors and
  latency), blame latest change 0%. The real check runs on dev after the full campaign.

### Verified

- 39 datasets tests, including validator failures on hand-built recordings, baseline rules, Wilson values
  and "the manifest changes when a test file or label changes".
- `.\tasks.ps1 check` passes.

---

## B4. Task 3.4: the full campaign (recorded; history reports and publishing left)

### What the 234 rows are

Each row of the plan is one staged incident: a fault, a seed that picks the fault's variant (how low the
limit is, which flag breaks, how big the spike is), a seed for the background noise, and the split it
belongs to. The runner breaks the app, waits for the alert, takes the snapshot (the bundle), fixes it and
writes the label (the true answer, from the fault controller, kept in a separate file). So every row
becomes one labelled example.

234 = 11 faults x 20 runs, plus 14 runs of `lock_contention`, the fault that appears only in test. Different
seeds make each run of a fault a little different, so a fault cannot be recognised by memorising one case.

| Split | Runs | Use |
|---|---|---|
| history | 77 | IncidentPilot's past experience: an LLM writes a short postmortem for each, and those go into the knowledge base (Qdrant) for the agent to search. |
| dev | 55 | practice cases for building and debugging, and the baseline validity check |
| validation | 44 | comparing prompts and designs while tuning |
| test | 58 | the final exam, frozen with a SHA-256 manifest and scored once; includes the 14 unseen-fault runs |

Only history is "experience" the agent learns from. The other 157 runs are labelled too, but used only to
measure the agent. Keeping them apart is what makes "it diagnosed incidents it had not seen" an honest claim.

### Timeline and what happened

- **2026-12-21 12:59.** Started after committing 3.3 (`b7f03ab`), so every bundle records a clean commit.
- **13:40, stopped for low memory.** Claude Code stops background jobs when the laptop is about to run out
  of memory (about 1 GB was left). Rows 0-2 were accepted; row 3 was cut off while saving its logs. Cleanup:
  the active fault reverted, noise stopped, the half-written bundle deleted, so row 3 is simply redone.
- **The cause and the fix (`45a17c4`).** The runner held all of a run's log lines in memory at once (about
  190k lines, plus a copy of each to drop duplicates), several hundred MB at the moment of saving, on top
  of Docker, Chrome and VS Code. It now writes each 5,000-line Loki page straight to the gzip file. Peak
  memory for logs fell to 34 MB, and re-fetching row 2's logs gave a byte-identical file, so bundles from
  before and after the fix match. Qdrant was stopped as well; Phase 3 does not use it.
- **14:03, resumed** from row 3. The runner skips rows already in `campaign.jsonl`; restarting costs only
  the 10-minute database warm-up.
- **Closing the lid** for a few minutes did not pause anything: no sleep events, scrape gaps stayed at 5 s,
  and the load generator logged no pause. Keep it open for the long stretches anyway.
- **On battery** the stack drains about 0.5% a minute, so the charger must stay in for a run this long.

### Result (2026-12-23, 01:54)

All 234 rows recorded, each accepted on its first counted attempt (0% discarded), 1.5 GB, about 8.6
minutes per run. Five interruptions, none lost data:

- **Memory pressure (5 times).** Claude Code stops its background tasks when Windows runs very low on
  memory, and Chrome was usually the biggest user. Each time: switch off the fault still active, stop
  the noise, delete the half-written bundle (it never got a label), restart. The campaign skips rows
  already in `campaign.jsonl` and re-records the interrupted row with the same seeds, so the data is
  the same as an uninterrupted run would give.
- **Power.** The charger kept slipping out; once the battery fell to 6%. One run on low battery took
  894 s instead of about 520 s (Windows slows the CPU to save power); it was still recorded correctly.

### What the quality report says (`datasets/reports/quality_report.md`)

- **Counts:** 20 bundles per fault (7 history, 5 dev, 4 validation, 4 test); `lock_contention` 14, all
  in test.
- **Validators:** schemas, splits, held-out fault, catalog, leakage and history reports all pass. The
  leakage scan reads every string in every bundle (including the full logs, about 17 minutes) and finds
  no fault name and no label value.
- **Noise:** a decoy change precedes 31% of incidents (target 30%); the fault's own change event shows
  in 57% of those that have one (target 60%).
- **Baselines on dev**, fitted on history. Alert-name lookup gets 45% overall: 100% on the "easy" faults
  (each has its own alert) but only 33% on errors and 0% on latency. Blame-latest-change gets 11%
  overall. Both stay at or below 40% on latency and errors, so the benchmark is valid: a model cannot
  score well there by reading the alert name or blaming the newest change. It has to investigate.

### Test split frozen

`datasets/manifests/splits.json` lists every bundle and its split; `test_sha256.txt` holds a SHA-256
checksum for each file of the 58 test bundles and their labels (580 lines). `freeze --verify` recomputes
them; any change to the test data later would show up as a mismatch.

## B5. Task 3.4b: history reports (done)

### What a history report is

A **postmortem** is the short write-up a team makes after an incident: what happened, when, what the
evidence showed, the cause, the fix and how to prevent it. Real companies keep hundreds of these, and an
on-call engineer searches them ("has this happened before?"). Our agent will do the same in Phase 4: Qdrant
holds one postmortem for each of the 77 **history** runs, and the agent's knowledge search finds similar
past incidents. Dev, validation and test runs never get a report, so the agent cannot look up the answer
to an incident it is scored on.

### How they are made

1. **Evidence digest (code, no AI):** `incident_datasets.history_reports` turns one bundle into about 9,000
   characters of plain facts: the alert, the changes in the hour before, the config, the database indexes,
   each metric's value in the 5 minutes before versus during the incident, the most frequent warning and
   error log messages with counts, and database session summaries. It adds the confirmed cause and fix from
   the label (allowed here: history runs are never scored).
2. **The model writes the report:** `mistralai/mistral-5-flash-20261217` at medium reasoning effort, prompt
   `history-report-v2` (decision 40). Mistral is a different model family from the agent's GPT model, so
   the agent does not just recognise its own writing style.
3. **Code checks the report:** every number and every quoted text must appear in the digest, so the model
   cannot invent data. Words like "injected", "simulated" or "test run", the fault names and the recording's
   ids are rejected. A rejected report is sent back once with the problems listed.
4. **About a quarter** of reports describe a wrong first guess that the team ruled out, as real postmortems
   do. Which ones is fixed by the bundle id, not chosen at random each time.

### Choosing the model (2026-12-23)

Five models wrote the same 10 reports; a Claude Sonnet model graded each one blind (1-5) on **faithful**
(every claim is in the evidence), **reasoning** (the evidence explains the cause) and **useful** (an on-call
engineer would learn from it). The code checks count too: "first try" means no invented number or quote.

| Model (reasoning effort) | Accepted | First try | Cost / report | Time / report | Faithful | Reasoning | Useful |
|---|---|---|---|---|---|---|---|
| Mistral 5 Flash (medium) | 10/10 | 10/10 | $0.0012 | 17 s | 4.2 | 3.1 | 3.4 |
| DeepSeek V4.1 Flash (medium) | 10/10 | 8/10 | $0.0014 | 16 s | 3.4 | 3.1 | 3.4 |
| DeepSeek V4.1 Flash (high) | 10/10 | 9/10 | $0.0026 | 22 s | 3.7 | 3.1 | 3.4 |
| MiniMax M3.1 Flash (medium) | 6/10 | 4/10 | $0.0016 | 9 s | 2.8 | 3.2 | 3.3 |
| DeepSeek V4 Pro (medium) | 7/10 | 7/10 | $0.0191 | 33 s | 3.1 | 2.9 | 3.0 |

- **Reasoning effort** is how long the model "thinks" before writing. High doubled the cost and added 40% to
  the time for a small gain, so medium it is.
- **Bigger is not better here:** DeepSeek Pro cost 14 times as much and scored lower.
- **The prompt mattered more than the model:** every model scored about 3 on reasoning. The grader said the
  reports invented times for the team's checks and restated the cause instead of explaining it. Prompt v2
  fixes both: times only from the evidence, and "explain the mechanism with the metrics that changed most".

**v2 pilot (the one to review):** 10/10 accepted on the first try, $0.013 in total (about $0.0013 and 19 s
per report). The traffic-burst report now cites the transactions endpoint jumping from 42.9 to 247
requests/s, which v1 missed. Only 4 were graded before the OpenRouter workspace's daily budget ($1.00) ran
out; they scored 4.0 / 3.0 / 4.0.

The whole comparison cost about $1, most of it the grading.

### How to review (about 20 minutes)

Open `datasets/output/history_reports/pilot_review.md` (in VS Code: Ctrl+Shift+V for the preview). For
each report, check:

1. **Does it read like a real postmortem?** A new team member should understand what broke and why.
2. **Is the root cause the right one for the alert?** For example, the "missing index" report should talk
   about slow transaction reads, not about the FX provider.
3. **Is the story believable?** The timeline is in time order; the evidence points to the cause; the
   prevention items are sensible.
4. **Does anything say the incident was made on purpose?** It should not ("injected", "test", "simulated",
   "fault controller").
5. **The wrong-first-guess reports** (marked `wrong first hypothesis: True`): is the wrong guess
   plausible, and does the report say what ruled it out?

You do not need to check numbers: the code already checked that every number is copied from the bundle.
If a report reads badly, say which one and why; I change the prompt (new prompt version) and re-run the
pilot before the bulk run.

### Result (2026-12-23 evening)

You reviewed the 10 pilot reports; the other 67 were generated with the same settings. 77 of 77 written,
0 rejected (72 passed on the first draft, 5 after the one retry), 7 per fault, $0.11 in total. The
connection to OpenRouter dropped once after 52 reports; the run was resumed and now retries once on a
dropped connection. All 77 are readable in `datasets/output/history_reports/all_review.md`.

## B6. Task 3.4c: publishing the data

The recordings are 1.5 GB, too large for git, so they go to a **GitHub release**: a page on the repository
where large files ("assets") can be attached and downloaded. `incident_datasets.package` makes four zips:

| Zip | Contents |
|---|---|
| `bundles.zip` | the 234 recordings (what the agent sees) |
| `labels.zip` | the answers and the plan, separate so runtime services never load them by accident |
| `history_reports.zip` | the 77 postmortems for the knowledge base |
| `campaign.zip` | every attempt of the campaign |

Each zip's SHA-256 checksum (a fingerprint of its exact bytes) is committed in
`datasets/manifests/release_sha256.txt`. The zips are built reproducibly (same order, fixed timestamps), so
anyone can rebuild them and get the same fingerprints, and `package --verify` checks downloaded copies.

### Published (2026-12-23, 19:25)

Release **`dataset-v1`**: https://github.com/priyankdc19/AI_Incident_Management/releases/tag/dataset-v1

GitHub computes its own SHA-256 for every uploaded file; all four zips match
`datasets/manifests/release_sha256.txt`, so the files online are exactly the ones built here. The first
attempt failed because GitHub wants a full commit id or a branch as the release target, not a short id;
the retry used `main`.

## Phase 3 closed

Every success criterion is met: the pilot passed all validators and you reviewed bundles; the validity check
passes on dev; 234 runs recorded (0% discarded); the test split is frozen with checksums; 77 history reports
generated and reviewed; STATUS updated; `.\tasks.ps1 check` passes (300 tests).

---

## Glossary (Phase 3)

| Term | Meaning |
|---|---|
| Bundle (replay bundle) | One recorded run: everything the tools would read at `observed_at`, no answer inside. |
| Label | The answer for one bundle, from the fault controller; stored separately. |
| `observed_at` | Webhook time + 60 s; "now" for the tools in replay mode. |
| Seed group | One plan row: its retries share seeds and always stay in one split. |
| Split | history, dev, validation or test; each run belongs to exactly one. |
| Held-out fault | `lock_contention`: only in test, never in RAG, measures diagnosing the unseen. |
| Leakage | Answer information reaching the model through a path it should not have. |
| Baseline | A simple rule scored on the same cases, to show what the agent adds. |
| Validity check | Baselines must score at most 40% on latency and errors, or the benchmark is too easy. |
| Root-cause code | One of 12 cause categories the diagnosis picks from, plus `unknown`. |
| Action catalog | The single list of remediation actions, their bounds and routes (`incident_catalog`). |
| Campaign runner | `incident_datasets.campaign`: injects, records, recovers, checks and labels each plan row. |
| Discard | An attempt thrown away by a check; the row is retried with the same seeds. |
| Quiet period | 5 minutes with no alert and no fault before each inject. |
| Leave-one-out | Score each case with a rule fitted on all the other cases, so the rule never sees its own answer. |
| Overfitting | A rule that memorises its training cases instead of learning something that carries over. |
| SHA-256 manifest | A list of file fingerprints; any change to a file changes its fingerprint. |
| Plan row | One staged incident: fault, variant seed, noise seed and split. |
| Postmortem | A short written review of an incident: what happened, evidence, cause, fix and prevention. |
| Wilson interval | A confidence interval for a proportion that behaves well with small samples. |

## Check yourself

1. Why is a label written by the fault controller more trustworthy than one written by a person reading the bundle?
2. Name three ways the answer could leak into a bundle, and the guard against each.
3. Why is `observed_at` webhook + 60 s, and why is nothing after it recorded?
4. A run is discarded and retried. Why must the retry stay in the same split?
5. What does `lock_contention` being only in test let you claim that the other faults cannot?
6. If alert-name lookup scores 70% on the errors group, what does that tell you about the benchmark?
7. Why are metrics stored as named query results instead of raw samples?
8. The label says `set_api_concurrency_limit(32)` and the agent proposes 64. Correct or not, and why?

## What comes next

- **Task 3.4 (recording now):** finish the 234 runs, then the history reports and the release (B4).
- **Then 3.3b and 3.3c:** the baseline validity check on dev and the test-split freeze, on the new bundles.
- **Then Phase 4:** MCP servers that serve these bundles in replay mode, and the RAG knowledge base.

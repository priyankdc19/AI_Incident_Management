# Phase 3 reading: fault campaign and datasets

Written 2026-12-19 at the start of Phase 3 and updated after each task. Current state: **task 3.1 done**
(dataset design and the shared action catalog).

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

- **Task 3.2:** the campaign runner and bundle writer, then the 24-run pilot (2 per fault). You review a few
  bundles to check they look like the live system. The time per run is measured to plan the overnight batches.

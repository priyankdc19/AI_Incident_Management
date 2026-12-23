# Choosing the LLM that writes the history reports

**Date:** 2026-12-22/23 · **Task:** Phase 3, task 3.4b · **Decision:** [decision 40](../../docs/DECISIONS.md)

**Outcome:** the 77 history postmortems are written by `mistralai/mistral-5-flash-20261217` at reasoning
effort medium, with prompt `history-report-v2`. In the comparison, Mistral was the most faithful to the
evidence and the cheapest of the candidates, at about the same speed. All 10 of its pilot reports passed the
automatic evidence checks on the first draft. The estimated cost of all 77 reports is about $0.10.

---

## 1. Why the project needs a "history report" model at all

IncidentPilot is an agent that investigates incidents in a demo financial application. Part of its toolkit
is a knowledge base (Qdrant, used for Agentic RAG in Phase 4), in which it can search past incidents,
the way an on-call engineer asks "has this happened before?".

We recorded 234 real incidents by breaking the demo app on purpose (the fault campaign) and split them into
four groups:

| Split | Runs | Use |
|---|---|---|
| history | 77 | turned into postmortems for the knowledge base; never scored |
| dev | 55 | development and the benchmark validity check |
| validation | 44 | tuning prompts and settings |
| test | 58 | frozen with checksums, scored once at the end |

A recorded incident is raw data: 30 minutes of metrics, about 200,000 log lines, change events, config and
database samples. An agent cannot usefully search that. Real teams write a **postmortem** after each incident:
a short document with a summary, timeline, evidence, root cause, fix and prevention. So each of the 77
history runs needs such a postmortem, and an LLM writes it from the recorded data.

### Rules the model had to satisfy (decision 17, `docs/DATASETS.md` section 8)

1. **Different model family from the agent.** The agent reasons with an OpenAI model and falls back to a
   local Qwen model. If the same family wrote the knowledge base, the agent might match on familiar wording
   rather than on the evidence. This excluded OpenAI and Qwen models.
2. **LLMs never write evidence or labels.** The model only describes data that was recorded from real runs;
   it cannot add measurements.
3. **Only history runs** are ever sent to the model. Dev, validation and test runs never are, so the agent
   cannot find the answer to an incident it is scored on.
4. **Pinned model and prompt**, stored with every report, so the knowledge base can be reproduced.
5. **A 10-report pilot with measured cost, reviewed by the owner,** before generating the rest.

---

## 2. How a report is produced

The model never sees the raw recording. The pipeline (`datasets/src/incident_datasets/history_reports.py`)
has three steps:

1. **Evidence digest (plain Python, no AI).** The recording is turned into about 9,000 characters of facts:
   - the alert that fired, with its time and value;
   - change events in the hour before;
   - the configuration and the database indexes at that moment;
   - every metric's median in the 5 minutes before the problem, against its minimum, maximum and last value
     during the problem;
   - the most frequent warning and error log messages, counted during the problem and in an equal window
     before it;
   - database session summaries (states, longest open transaction, lock waits, slowest queries);
   - the confirmed root cause and fix, taken from the label. This is allowed only because history runs are
     never scored.
2. **The model writes the postmortem** as JSON: title, summary, timeline, evidence, first hypothesis, root
   cause, fix, prevention.
3. **Automatic checks (plain Python, no AI).** A report is rejected if it
   - contains a number that does not appear in the digest (invented or "rounded" data),
   - puts text in quotation marks that does not appear in the digest (an invented quote),
   - says the incident was staged ("injected", "simulated", "test run", "fault controller", ...), or
   - contains a recording identifier (run id, seeds, internal fault names).

   A rejected draft goes back to the model once with the list of problems. If the second draft fails too,
   the report is dropped.

About a quarter of the reports (chosen by a hash of the bundle id, so the choice is fixed) are asked to
describe a plausible wrong first hypothesis that was ruled out, as real postmortems often do.

---

## 3. How the models were compared

### Candidates

All candidates were chosen from OpenRouter's catalogue on 2026-12-22. They had to support JSON output and
the reasoning setting, and come from a family other than OpenAI or Qwen. "Flash" models are the low-cost,
fast tiers of each family. One larger model was added to test whether size helps.

| Candidate | Why it was included | Price per million tokens (in / out) |
|---|---|---|
| `deepseek/deepseek-v4.1-flash-1017` | first choice: cheap, dated snapshot, the example family named in decision 17 | $0.10 / $0.29 |
| the same at **high** reasoning effort | to see whether more "thinking" improves the reports | same |
| `deepseek/deepseek-v4-pro-0813` | a larger model in the same family: does size help? | $0.66 / $1.98 |
| `mistralai/mistral-5-flash` | another family, a similar price tier | $0.08 / $0.24 |
| `minimax/minimax-m3.1-flash` | another family, a similar price tier | $0.08 / $0.30 |
| `google/gemini-helium` | another family, a mid price tier | $1.50 / $7.50 |

**Reasoning effort** sets how much hidden "thinking" a model does before it answers. More thinking usually
costs more and takes longer. Before this comparison the effort had not been set, so it depended on the
provider's default. It is now set explicitly and stored with each report.

### Test set

The same **10 history runs** for every model: the first history run of each of 10 different faults. They
cover an API outage, a missing database index, a connection-pool exhaustion, a bad feature flag, a slow and
a failing external provider, a traffic burst, a stopped worker, a bad worker config and bad input data. Every
model received the same digest and the same prompt, and all ran at the same time.

### What was measured

| Measure | How |
|---|---|
| **Cost** | the USD cost reported by OpenRouter per request, summed per report (a second draft counts too) |
| **Time** | wall-clock seconds per report, including a second draft |
| **Accepted / first try** | the automatic checks from section 2: did the report pass, and did it pass on the first draft? This is an objective measure of invented numbers and quotes. |
| **Quality (1-5)** | a blind grader, see below |

**Blind grader.** `anthropic/claude-sonnet-5.6`, a family that none of the candidates belong to, graded every
accepted report at temperature 0. It saw the evidence digest and the report, but not which model wrote it.
It gave three scores from 1 to 5, each with a one-sentence reason:

- **faithful:** is every claim supported by the evidence?
- **reasoning:** does the cited evidence explain *why* this is the cause (not just restate it)? Is the timeline
  in order? If there is a wrong first hypothesis, is it plausible and correctly ruled out?
- **useful:** would an on-call engineer who meets similar symptoms learn how to recognise and fix the cause?

Using an LLM to grade *wording* is allowed by decision 17. Accuracy of the agent itself is never graded by an
LLM; it is scored by exact match against the labels.

---

## 4. Results

### Round 1: prompt v1, all candidates

| Model | Effort | Accepted | First try | Cost / report | Time / report | Output tokens | Faithful | Reasoning | Useful |
|---|---|---|---|---|---|---|---|---|---|
| **Mistral 5 Flash** | medium | **10/10** | **10/10** | **$0.0012** | 17.4 s | 2,753 | **4.2** | 3.1 | 3.4 |
| DeepSeek V4.1 Flash | medium | 10/10 | 8/10 | $0.0014 | 15.6 s | 3,256 | 3.4 | 3.1 | 3.4 |
| DeepSeek V4.1 Flash | high | 10/10 | 9/10 | $0.0026 | 22.0 s | 4,787 | 3.7 | 3.1 | 3.4 |
| MiniMax M3.1 Flash | medium | 6/10 | 4/10 | $0.0016 | **9.0 s** | 1,823 | 2.8 | 3.2 | 3.3 |
| DeepSeek V4 Pro | medium | 7/10 | 7/10 | $0.0191 | 32.7 s | 4,935 | 3.1 | 2.9 | 3.0 |
| Gemini Helium | medium | – | – | – | – | – | – | – | – |

Grades are averages over each model's accepted reports. Gemini returned HTTP 403 on every request. The most
likely cause is the OpenRouter workspace's $1.00 daily budget (section 6), so it was not compared.

### What round 1 showed

1. **Medium reasoning effort is enough.** For DeepSeek Flash, high effort cost 1.9 times as much and took
   40% longer than medium. It gained 0.3 in faithfulness and nothing in reasoning or usefulness.
2. **A bigger model did not help.** DeepSeek V4 Pro cost about 14 times as much as the flash models, was the
   slowest, failed the evidence checks on 3 of 10 reports and scored lowest.
3. **Mistral 5 Flash was best on cost and accuracy.** It was the only model whose every first draft passed
   the evidence checks, it scored highest on faithfulness and it was the cheapest. It was only about 2 s
   slower than DeepSeek Flash.
4. **MiniMax was fastest but unreliable.** 4 of 10 reports were dropped for invented numbers.
5. **The prompt limited every model.** Reasoning was about 3 out of 5 for every candidate, which points to the
   prompt, not the model. The grader's notes repeated two problems:
   - the reports invented times for the team's actions ("checked the logs at 10:03"), which the recording
     does not contain;
   - they restated the cause instead of explaining it from the evidence. For example, every traffic-burst
     report missed the clearest sign: successful requests on the transactions endpoint rising from about 43
     to 247 per second.

### Round 2: prompt v2 on the chosen model

Three changes to the prompt:

1. A timeline entry gets a time only if that time is in the evidence. The team's checks are described
   without times.
2. Explain the mechanism: name the metrics and log messages that changed most between "5 min before" and
   "during", and say why each points to the cause.
3. The wrong first hypothesis gets no time or timeline entry of its own.

| Model | Effort | Accepted | First try | Cost / report | Time / report | Faithful | Reasoning | Useful |
|---|---|---|---|---|---|---|---|---|
| `mistralai/mistral-5-flash-20261217` | medium | 10/10 | 10/10 | $0.0013 | 18.9 s | 4.0* | 3.0* | 4.0* |

\* Only 4 of the 10 were graded before the daily budget ran out, so these grades are indicative only.

**Example of the improvement** (the traffic-burst incident, first evidence point):

- **v1:** *"In the 139 s after the problem began, demo-api logged 865 "GET /api/fx/quote 503", 637 "POST
  /api/transfers 503" ... errors; each had before: 0."* This lists the errors but not what caused them.
- **v2:** *"For /api/accounts/{account_id}/transactions, 503 responses rose from 5 min before median 0 to
  during max 291 ..., while 200 responses rose from median 42.9 to max 247 and last 195; this matches a
  traffic surge turning into server errors."* This shows the surge itself and links it to the errors.

The grader's remaining notes on v2: some reports still describe team checks that the recording does not
contain, and some links from evidence to cause are stated rather than shown. The first is largely built into
asking for an investigation story, and the second is minor, so v2 was accepted.

---

## 5. Decision

| Setting | Value | Reason |
|---|---|---|
| Model | `mistralai/mistral-5-flash-20261217` | most faithful and cheapest, all drafts passed the checks; a family other than OpenAI or Qwen |
| Version | the dated snapshot `-20261217`, not the alias `mistral-5-flash` | an alias can be moved to a newer model; the snapshot cannot |
| Reasoning effort | medium | high cost twice as much for a small gain |
| Temperature / seed | 0.3 / 7 | little variation; repeat runs mostly reproduce |
| Prompt | `history-report-v2` | fixes the two weaknesses the grader found |
| Retries | one, with the problems listed | most drafts that fail are fixed by one retry |

Every report stores the model, effort, prompt version, number of attempts, the problems in rejected drafts,
the time taken and the token usage and cost. Anyone can see exactly how each report was produced.

The owner then reviewed the 10 pilot reports and the other 67 were generated with the same settings
(section 6).

---

## 6. The bulk run (2026-12-23)

The owner reviewed the 10 pilot reports and approved them. The other 67 were then generated with the same
pinned settings.

- **77 of 77 written, 0 rejected.** 72 passed the evidence checks on the first draft; 5 needed the one
  retry. Every report records the same model, effort and prompt version.
- **Coverage:** 7 reports for each of the 11 faults in the history split. The held-out fault
  (`lock_contention`) has none, by design.
- **Wrong first hypothesis:** 27 of 77 (35%). The fixed hash selects a little more than the planned quarter
  on this set of bundle ids.
- **Cost:** $0.111 for all 77 reports.
- **One interruption:** the connection to OpenRouter dropped mid-answer after 52 reports. The run was
  resumed (finished reports are skipped), and a single retry on a dropped connection was added.

## 7. Limitations

- **Small sample.** 10 reports per model, and only 4 graded reports for v2. The differences in grades
  between Mistral and DeepSeek Flash (4.2 against 3.4 faithfulness) are meaningful in direction but not
  precise. The objective check results (10/10 against 8/10 first try) support the same choice.
- **One grader.** A single LLM grader can have its own preferences. It was blind to the model names and used
  temperature 0, and its notes were read by hand and matched what the automatic checks found.
- **Gemini was not tested.** All its requests were refused, most likely because of the budget limit below.
- **Budget limit.** The OpenRouter workspace has a $1.00 daily budget. The comparison used it up: about $0.20
  for generating reports and about $0.70 for grading.

## 8. Reproducing it

- Generator: `uv run python -m incident_datasets.history_reports pilot` (the 10 pilot reports) or `all`.
- Checks: `problems()` and `evidence()` in `datasets/src/incident_datasets/history_reports.py`, with tests in
  `datasets/tests/test_datasets_history_reports.py`.
- The comparison and grading script was a one-off and is not kept in the repository; its method is the one
  in section 3.

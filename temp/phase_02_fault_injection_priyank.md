# Phase 2 reading: fault injection and the controller

Written 2026-12-18 at the start of Phase 2 and updated after each task. Current state: **Phase 2 complete**
(tasks 2.1–2.3: the controller and the first 8 faults, noise and the last 4 faults, and the inject–fix–recover
check that proves all 12).

The file has two halves:

- **Part A, background reading.** It summarises the material the phase file asks you to read (Google SRE book
  chapters, the RED and USE methods, chaos-engineering fault catalogs, real postmortems), and explains why each
  piece matters for this project. It does not replace the originals, so read them too. It tells you what to look
  for while reading.
- **Part B, what was built.** It explains each task: what exists now, how it works and why it was built that way.

---

# Part A: background reading

## A1. Monitoring Distributed Systems (Google SRE book, chapter 6)

The chapter's main ideas:

- **The four golden signals**:
  - **latency:** how long requests take; measure failed requests separately;
  - **traffic:** how much demand there is;
  - **errors:** how many requests fail;
  - **saturation:** how full the most constrained resource is.

  If you can only measure four things about a user-facing system, measure these.
- **Symptoms vs causes.** A symptom is what users feel ("requests are slow"); a cause is why ("the connection
  pool is too small"). Alert on symptoms, because they are what matters and they catch causes you never thought
  of. Use cause-level data for *debugging*, not for paging.
- **Black-box vs white-box monitoring.** Black-box checks the system from outside, the way a user would ("is it
  up?"). White-box uses the system's own metrics and logs. Black-box shows a problem that is happening now;
  white-box also shows problems that are about to happen and helps find causes.
- **Every page must be actionable.** An alert that needs no action, or that a script could handle, should not
  wake a person. Too many noisy alerts teach people to ignore alerts.
- **Keep it simple.** Rules that catch real incidents should be simple, predictable and reliable. Clever rules
  that are rarely used become wrong without anyone noticing.

**Why it matters here.** IncidentPilot's alerts are deliberately symptom-only (`ApiHighLatency`,
`ApiHighErrorRate`, ...). Twelve different causes share six symptoms, so the alert alone cannot tell the agent
what is wrong. It must investigate with white-box data (pool usage, DB activity, config, logs) through MCP
tools. That is the whole point of the project: if alerts named causes, there would be nothing to investigate.

## A2. Effective Troubleshooting (Google SRE book, chapter 12)

- **The hypothetico-deductive loop**:
  1. Start from the problem report.
  2. **Triage:** how bad is it, and stop the bleeding first.
  3. **Examine:** look at metrics, logs and the system's current state.
  4. **Diagnose:** form a hypothesis about the cause.
  5. **Test:** check the hypothesis against the system. Can you make it happen again? Does changing X make it
     go away?
  6. **Treat:** fix it, then confirm the fix worked.
- **"What, where, why"**: what is the system doing, where are its resources going, why is it behaving this way.
- **What touched it last.** Systems tend to stay working until something changes: a deploy, a config change or
  a shift in traffic. Recent changes are a good first place to look, *but not proof*.
- **Common pitfalls**:
  - looking at symptoms that are not relevant;
  - misunderstanding how the system works;
  - latching on to a correlation that is not causation (the classic: "a deploy happened just before, so the
    deploy did it");
  - hunting for a rare cause when a common one fits ("when you hear hoofbeats, think horses, not zebras");
  - assuming the first hypothesis is right and never testing it.
- **Negative results are useful.** An experiment that rules a hypothesis out is progress; write it down.
- **Simplify and reduce.** Split the system and test pieces until the faulty one is isolated.

**Why it matters here.** IncidentPilot's LangGraph workflow (triage, investigate, retrieve knowledge, diagnose,
propose, approve, execute, verify) is this loop written as code. Phase 2 deliberately sets the pitfalls as
traps:

- **Decoy changes** (task 2.2) catch "blame the latest change".
- **Shared symptoms** catch "match the alert name".
- **Tempting wrong fixes,** such as "restart the API", work briefly or not at all, so they catch "treat without
  testing".
- **Verification after the fix** is the "confirm the fix worked" step.

## A3. Postmortem Culture (Google SRE book, chapter 15)

- A **postmortem** is a written record of an incident: impact, timeline, root cause(s), what triggered it, what
  went well and badly, and **action items** with owners.
- **Blameless.** It looks for what in the system and process allowed the failure, not who to punish. People
  who fear blame hide information, and the next incident gets worse.
- **When to write one.** Write one for user-visible outages, data loss, an on-call engineer having to step in,
  long resolution times, or a monitoring failure (the incident was found by a human, not an alert).
- Postmortems are shared and reviewed, so a whole organisation learns from one team's incident.

**Why it matters here.** IncidentPilot's final node writes a **report**, which is a small postmortem. Phase 3
builds "history" reports from recorded runs, and Phase 4 indexes them for RAG. Past postmortems are the
knowledge base the agent searches when it meets a new incident ("we saw this pattern before; the fix was
...").

## A4. RED and USE methods

Two checklists for "what should I measure?":

| Method | For | Measure | Origin |
|---|---|---|---|
| **RED** | request-driven services (APIs) | **R**ate (requests/s), **E**rrors (failed/s), **D**uration (latency distribution) | Tom Wilkie |
| **USE** | resources (CPU, memory, disks, pools, queues) | **U**tilization (% busy), **S**aturation (queued work), **E**rrors | Brendan Gregg |

RED tells you *that* users suffer; USE tells you *which resource* is the bottleneck.

**How our metrics map to them:**

- **RED for the API:**
  - rate: `http_requests_total`;
  - errors: `http_requests_total{status=~"5.."}`;
  - duration: `http_request_duration_seconds`.
- **USE for the resources:**
  - DB pool: `db_pool_in_use` vs `db_pool_size` (utilization), requests waiting for a connection
  - API request slots: `http_requests_in_flight` vs `http_requests_in_flight_limit`
    (saturation, seen as latency), and pool timeouts (errors, in the logs);
  - worker: `jobs_processed_total` vs `jobs_failed_total`, and `job_queue_depth` (saturation);
  - API threads: `http_requests_in_flight` vs the shedding limit.

**In practice:** the alerts are RED-level (symptoms), and the agent's investigation is USE-level (causes). For
example, `ApiHighLatency` (RED) plus a full pool with requests waiting (USE) points to the pool, while the same
alert with a free pool and a slow dependency points to the FX provider.

## A5. Chaos engineering and the fault catalogs (Chaos Mesh, LitmusChaos)

**Chaos engineering** means breaking a system on purpose, in a controlled way, to learn how it behaves. Its
principles (from *Principles of Chaos Engineering*):

1. Define **steady state**, the measurable "healthy" behaviour (for us: no alerts, p95 about 60 ms, 0 errors).
2. Hypothesise that steady state continues during the experiment.
3. Inject real-world events: crashes, latency, bad config, resource exhaustion.
4. Try to disprove the hypothesis.
5. **Minimise the blast radius**, so an experiment can always be stopped and undone.

**Chaos Mesh** (Kubernetes) and **LitmusChaos** offer ready-made fault types. Their catalogs group roughly as:

| Category | Examples in those tools | Our faults |
|---|---|---|
| Process / pod | pod kill, container kill, pod failure | `api_down` |
| Network | delay, loss, corruption, partition, bandwidth | `fx_provider_slow`, `fx_provider_errors` (at the dependency) |
| Stress | CPU hog, memory hog | `transient_spike` (load, not stress) |
| I/O and storage | disk latency, I/O errors, disk fill | (not modelled; would need host access) |
| Application / HTTP | HTTP abort, delay, response patching | `bad_feature_flag` |
| Time / DNS / kernel | clock skew, DNS errors, kernel faults | (not modelled) |
| Database (custom) | usually user-built | `db_connection_leak`, `missing_index`, `lock_contention`, `bad_input_batch` |
| Config / jobs (custom) | usually user-built | `worker_bad_config`, `worker_paused` |

Our catalog leans to **application and database faults**, because those are what a diagnosis agent must
reason about. Infrastructure faults like pod kill mostly have one obvious answer ("restart it"). We need just
one (`api_down`) as the easy case.

**Why it matters here:**

- The fault controller is a small chaos tool. Its safety features follow the "minimise blast radius" principle:
  auto-revert, idempotent revert, one fault at a time, and cleanup on startup.
- The **inject–fix–recover check** (task 2.3) is the "disprove the hypothesis" step applied to our labels. A
  label such as "the correct fix for this fault is X" is only trusted once an experiment shows that X recovers
  the system and the tempting wrong fix does not.

## A6. Reading real postmortems (`danluu/post-mortems`)

That repository links hundreds of public postmortems from many companies. When you read 15–20 of them, look for
these recurring patterns (the reason for the reading is to see them yourself):

- **Config changes cause many outages,** often more than code deploys, because config often skips the review
  and staged rollout that code gets. Our faults: `bad_feature_flag`, `worker_bad_config`, `api_concurrency_limit_too_low`.
- **Cascading failures.** One slow component makes callers queue, retries multiply the load, and the whole
  system falls over. We met this in Phase 1.4 (the index test locked up the API until load shedding was added).
- **Retry storms and metastable failures.** The system stays broken after the trigger is removed, because the
  recovery work itself keeps it overloaded.
- **Dependency failures.** A third-party service is slow or failing, and the fix is to degrade gracefully (cached
  data, feature off) rather than "fix" the dependency. Our faults: `fx_provider_slow` and `fx_provider_errors`,
  whose correct fix is cached rates.
- **Database problems:** missing indexes after a migration, lock contention from a long transaction, connection
  pool exhaustion and connection leaks.
- **Detection gaps.** The outage was noticed by customers, not alerts.
- **Misleading signals.** The first theory was wrong, often because a coincidental change was blamed. This is
  exactly what our decoy changes simulate.
- **Good postmortems are blameless,** have a clear timeline, separate trigger from root cause, and list concrete
  action items.

Questions to ask of each postmortem you read:

1. What was the **symptom**, and what was the **cause**?
2. How long did it take to get from one to the other?
3. What misled people?
4. Was the first fix correct?

These are exactly the questions IncidentPilot is evaluated on.

## A7. How the reading shapes Phase 2

| Idea from the reading | Where it shows up in Phase 2 |
|---|---|
| Alert on symptoms, debug with causes | Alerts never name a cause; the agent investigates with tools |
| Many causes, few symptoms | 12 faults share 6 alerts, so the alert name alone is not enough |
| "What touched it last" is a hint, not proof | Own change events only about 60% of the time, decoy changes about 30% (task 2.2) |
| Correlation is not causation | Decoys and noise (task 2.2) |
| Test the hypothesis, confirm the fix | Inject–fix–recover check (task 2.3); verification node later |
| Minimise blast radius | Auto-revert, idempotent revert, one fault at a time, startup cleanup |
| Degrade gracefully around a bad dependency | FX faults are fixed with cached rates, not by "fixing" the provider |
| Not every alert needs an action | `transient_spike` (do nothing), `bad_input_batch` (escalate to a human) |

---

# Part B: what was built

## B1. Task 2.1: the controller service and the first 8 faults

### What the fault controller is

A separate FastAPI service (`services/fault_controller`, port 8002). It is the "lab technician": it breaks the
demo app on purpose, remembers exactly what it broke (the **ground truth**), and puts things back. IncidentPilot
must never see that memory. Only the Phase 3 campaign runner and the Phase 7 evaluation runner may use it.

```
                X-API-Key (fault key)                 Docker socket
 campaign  ---------------------------->  fault       -------------->  stop/start demo-api
 runner        POST /faults/{type}/inject controller  FX control key
 (Phase 3)     POST /faults/{run}/revert   :8002      -------------->  FX stub delay
               GET  /faults/active          |         SQL (admin)
                                            |         -------------->  demo_app runtime config, index
 remediation  ----------------------------> |
 server          X-API-Key (ops key)        |   ground_truth.fault_runs   (incidentpilot database)
 (Phase 4)       POST /ops/restart/{api|worker}
```

### The endpoints

| Endpoint | Key | What it does |
|---|---|---|
| `POST /faults/{fault_type}/inject` | fault key | Starts a fault. The body can carry a `seed`, `params` overrides and a `noise_seed`. 201 = new run; 200 = that fault was already active (same run returned); 409 = a different fault is active. |
| `POST /faults/{run_id}/revert` | fault key | Undoes a run. Reverting a finished run returns it unchanged. |
| `GET /faults/active` | fault key | The active run, if any. |
| `POST /ops/restart/{service}` | **ops** key | Restarts `api` or `worker` only; anything else is refused with 403. This is what the remediation server will call for `restart_service`. |
| `GET /health` | none | For the container health check. |

The two keys are deliberately different, and the settings refuse to start if they are equal. The remediation
server will hold only the ops key, so even a compromised remediation path cannot inject faults or read ground
truth.

### The 8 faults

| Fault | How it is injected | Variant params | Expected alert | Correct fix | Tempting wrong fix |
|---|---|---|---|---|---|
| `api_down` | Docker: stop the `demo-api` container | none | ApiUnavailable | `restart_service(api)` | none |
| `api_concurrency_limit_too_low` | `service_config.max_in_flight_requests` = 2–4 | `limit` | ApiHighErrorRate (fast 503s) | `set_api_concurrency_limit(32)` | `set_db_pool_size`, or `restart_service(api)` (the setting lives in the DB, so a restart keeps it) |
| `db_connection_leak` | flag `conn_reuse_v2` on | none | ApiHighLatency, worsening | flag off | `set_db_pool_size` (bigger pool only delays it) |
| `missing_index` | `DROP INDEX CONCURRENTLY ix_transactions_account_created` | none | ApiHighErrorRate / latency | `recreate_index` | `set_db_pool_size` |
| `fx_provider_slow` | FX stub control: delay 2–9 s | `delay_seconds` | ApiHighLatency | flag `fx_cached_rates` on | DB actions |
| `bad_feature_flag` | flag `fx_rounding_v2` on (quotes from or to JPY/CHF fail) | none | ApiHighErrorRate | flag off | `restart_service(api)` |
| `worker_bad_config` | new worker config version with one invalid field | `broken_field` (4 choices) | JobFailureRate | `restore_worker_config` | `restart_service(worker)` |
| `worker_paused` | `service_config.worker_concurrency` = 0 | none | JobBacklogGrowing | `set_worker_concurrency(2)` | `restart_service(worker)` |

The "expected alert" and "tempting wrong fix" columns were **hypotheses** when this table was written. Task
2.3's inject–fix–recover check has since proven them for all 12 faults (section B3). The live check at the end
of this section shows which alerts fired in task 2.1.

### Ground truth and the database roles

Every injection writes one row to `ground_truth.fault_runs`:

- `run_id`, `fault_type`, `seed`, `params`, `noise_seed`;
- `previous` (the values the fault replaced);
- `started_at`, `ended_at`, `expires_at`;
- `expected_root_cause`, `expected_proposal`;
- `status` (`active`, `reverted` or `auto_reverted`).

**New concept: database roles and grants.** A Postgres *role* is a login with its own rights. A *grant* gives a
role a specific right (connect to a database, use a schema, read a table). Rights are checked by Postgres
itself, so a bug in our Python code cannot bypass them.

| Role | Rights on `ground_truth` | Used by |
|---|---|---|
| `fault_controller` | owner (read and write) | the controller |
| `eval_runner` | read only (`SELECT`) | Phase 7 evaluation runner |
| `incidentpilot_app` | none: "permission denied for schema ground_truth" | IncidentPilot (Phase 5) |

This enforces the AGENTS.md rule "runtime agents must never read ground-truth labels" in the database, not in
code. It is tested, and it was also checked on the live database. A one-shot `fault-setup` container creates
the roles and the schema, the same pattern as `demo-setup`.

### Docker socket access (new Docker concept)

**The Docker socket** (`/var/run/docker.sock`) is the file through which programs send commands to Docker
("stop this container"). Mounting it into a container lets that container control every other container, which
is effectively root on the Docker machine. That is why AGENTS.md lets only the fault controller have it, and why
remediation goes through the narrow `/ops/restart` endpoint instead.

On Docker Desktop the socket belongs to user root and group 0. The controller runs as a normal user and joins
group 0 (`group_add: ["0"]` in Compose), which is enough to use the socket without running as root. It finds
containers by the labels Compose puts on them (`com.docker.compose.service=demo-api`), so container names do
not matter.

### Why config faults bypass the admin API

The demo admin API writes a change event for every change, and the event names the exact setting
("config update: db_pool_size=2"). If faults went through it, every config fault would announce its own cause
in the change log, which breaks the "no agent-visible text names the cause" rule.

The controller therefore writes directly to the runtime config tables, and the demo app picks the change up
within 5 seconds. This is like a change made outside the normal process ("out-of-band"), which happens in real
life too. Task 2.2 adds a neutral change event (for example "config update: api settings") to about 60% of
config faults. Reverts write no change event.

### Safety features

- **One fault at a time,** enforced by a unique database index, not just in code.
- **Idempotent:** injecting the active fault again, or reverting twice, changes nothing.
- **Recorded before applied.** If the controller crashes halfway through an injection, the run is still in the
  table, and startup cleanup reverts it.
- **If applying fails,** the controller undoes it at once, marks the run `reverted`, and reports the error.
- **Auto-revert.** A fault reverts itself after 15 minutes (`FAULT_AUTO_REVERT_SECONDS`) even if nobody calls
  revert. A background thread checks every 5 seconds.
- **Startup cleanup.** When the controller starts, any run still `active` belongs to a process that died, so it
  is reverted.
- **Revert also resets the fix.** For example, reverting `fx_provider_slow` also turns `fx_cached_rates` back
  off. The next run then starts from the same healthy baseline, whatever the agent changed.
- **Controller logs stay on stdout.** They name faults, so they are never written to the log files that Alloy
  ships to Loki, which is where IncidentPilot reads logs.

### Variants and seeds

Each fault draws its parameters from a seed with Python's `random.Random(seed)`, so the same seed always
reproduces the same variant. The seed is recorded with the run. Today's variants are about *strength or form*:
concurrency limit 2–4, FX delay 2–9 s, and which worker config field is broken. Start delay and traffic level are
chosen by the Phase 3 campaign runner, because it is the one that calls inject and drives the load.

### Tests

There are 72 new tests:

- keys (401 without a key, with a wrong key, and with the other service's key);
- the restart allowlist (403 for `postgres`, `fx-stub`, ...);
- double inject and double revert;
- each fault changing the database and revert restoring it;
- no change events written;
- seeds reproducible;
- auto-revert and startup cleanup;
- a failed inject being rolled back;
- `incidentpilot_app` denied and `eval_runner` read-only;
- the one-active-run constraint.

Docker and the FX stub are replaced by small fakes in unit tests. The real database is used throughout.

### Live check results

**How the check works.** A script ran `scripts/load.py --mode variable --rate 100` (traffic swings between
about 60 and 140 requests/s over 10 minutes). For each fault it injected with seed 2101, polled Prometheus until
the expected alert reached `firing` (up to 10 minutes), reverted, waited until no alert was active, and checked
`/health`. "Peak errors" is the highest 1-minute 5xx share seen while the fault was active.

| Fault | Alert that fired | Time to fire | Peak errors | Alerts clear after revert |
|---|---|---|---|---|
| `api_down` | ApiUnavailable | 45 s | – (no scrapes) | 10 s |
| `api_concurrency_limit_too_low` (limit 4) | ApiHighErrorRate | 91 s | 9.1% (p95 0.06 s) | 25 s |
| `api_concurrency_limit_too_low` (limit 2) | ApiHighErrorRate | 71 s | 28.2% (p95 0.06 s) | 55 s |
| `db_connection_leak` | ApiHighErrorRate (latency also pending) | 75 s | 98.9% (p95 5.9 s) | 65 s |
| `missing_index` | ApiHighErrorRate | 71 s | 61.1% (p95 1.0 s) | 60 s |
| `fx_provider_slow` (7.5 s delay) | ApiHighLatency (errors also fired) | 121 s | 38.5% (p95 8.1 s) | 55 s |
| `bad_feature_flag` | ApiHighErrorRate | 106 s | 6.9–7.6% | 20–25 s |
| `worker_bad_config` (ratio_precision) | JobFailureRate | 91 s | – (worker only) | 100 s |
| `worker_paused` | JobBacklogGrowing | 81 s | – (worker only) | 10 s |

The API answered `/health` after every revert, and every fault's own revert brought the system back.

**What the check found, and what changed (decision 29).** This is why the live check exists: two faults passed
every unit test but did nothing visible under real traffic.

- `db_pool_too_small` never fired, at pool sizes 3, 2 or 1, even across a full traffic peak. Each request holds
  a database connection for only 3–5 ms, so one connection can serve about 200 requests/s, more than our peak.
  A trial change that held the connection for the whole request did not change that and was undone. A fault
  that never shows a symptom teaches the agent nothing, so it was **replaced** by
  `api_concurrency_limit_too_low`: the API's limit on requests in progress (normally 32, see decision 27) is
  now a runtime setting, and the fault sets it to 2–4. The API then turns requests away with fast 503s while
  latency and pool use stay low. That keeps the useful confusion: `db_connection_leak` and `missing_index`
  also end in "too many requests in progress" 503s, but with high latency and a full pool.
- `bad_feature_flag` raised errors on about 4% of requests, under the 5% alert threshold, because only quotes
  *into* CHF or JPY failed. The broken rounding now looks up both currencies, so any quote from or to CHF or
  JPY fails (about 7% of requests).
- Lesson: a fault is only "real" once you have watched it break the system under realistic load. Calibration
  numbers (how strong a fault must be to cross an alert threshold) come from measurement, not from reasoning.
- Side finding: `scripts/load.py` once got stuck at its own 1,000-request client cap while Prometheus showed the
  API healthy. That was the load tool itself; fixed after task 2.3 (section B4).

## B2. Task 2.2: noise, decoys and the last 4 faults

### Why noise and decoys exist

A real production system is never quiet. While something is broken, other teams are deploying, certificates
rotate, autoscalers add replicas, someone flips a feature flag, and the logs are full of ordinary client mistakes.
An agent tested only on a silent system learns a bad habit: "the one change event I see is the cause". Task 2.2
makes the demo system noisy in the same ways, so IncidentPilot has to check evidence instead of grabbing the
nearest change. Remember the SRE troubleshooting chapter: correlation with a recent change is a hypothesis to
test, not a conclusion.

### The three kinds of change event a run can see

| Kind | When | Example | Who writes it |
|---|---|---|---|
| Noise | every 60–240 s while noise runs | "deploy: statements-service 3.8.2 (PDF footer wording)" | noise generator |
| The fault's own event | 60% of runs, config faults only | "config update: api settings" | the controller, as `config-sync` |
| Decoy | 30% of runs, any fault | "config update: cache settings", 1–5 min before the run | the controller |

- **Own event:** a real config change usually leaves a trace, but often a vague one, and sometimes none (someone
  edited the database directly). So the event is there only 60% of the time, and never says what changed.
  Faults that come from outside the app (a lock from another client, the FX provider, an upstream import, a
  traffic burst, a stopped container) never write one.
- **Decoy:** a harmless change placed just before the fault, to tempt the "blame the latest change" baseline.
  It is written at inject time with an earlier timestamp, so the run needs no waiting period.
- The seed decides both, so a run can be repeated exactly. Both are stored in the run's new `context` column,
  so the evaluation runner knows which runs had a decoy (useful for scoring "did the agent fall for it?").

### The noise generator

`POST /noise/start` (optionally with a seed) and `POST /noise/stop`. Every 60–240 s it picks one action:

- **Routine change (60%):** a line from a frozen list of deploys of unrelated services, certificate rotation,
  scaling and quota changes.
- **Harmless flag toggle (20%):** flips one of five flags no code path reads, and records it in exactly the words
  the admin API uses ("feature flag beta_dashboard_widgets set on"). Stopping noise puts the flags back.
- **Harmless warnings (20%):** 1–3 ordinary bad client requests (an unknown account, a too-large page size, an
  unsupported currency, a transfer with too much money or three decimal places). Each leaves one warning line in
  the API log and changes nothing.

All noise text lives in `services/fault_controller/src/fault_controller/noise_text.py`: written once, reviewed,
and frozen, so runs are comparable and the leak-word test can check every string.

### The last 4 faults

| Fault | How it is injected | Variants | Alert seen | Correct answer | Tempting wrong answer |
|---|---|---|---|---|---|
| `lock_contention` | a session named `reporting-batch`, logged in as the plain role `reporting`, locks account rows with `SELECT ... FOR UPDATE` and keeps its transaction open | 50%, 75% or 100% of accounts | ApiHighErrorRate (+ latency) | `terminate_blocking_session(pid)` | `restart_service(api)` (the lock is in the database, not the API) |
| `fx_provider_errors` | FX stub control: error rate 80–100% | error rate | ApiHighErrorRate, low latency | `set_feature_flag(fx_cached_rates, true)` | `restart_service(api)` |
| `bad_input_batch` | 3–12 ledger rows reconciliation rejects, written by a session named `ledger-import` | negative amount, unknown kind, or a transfer leg without its pair; row count | ReconciliationMismatch | `escalate_to_human` | any action (no action repairs data) |
| `transient_spike` | the controller sends +400–500 requests/s for 120–180 s, then stops by itself | rate, duration | ApiHighErrorRate that clears on its own | `no_action_monitor` | any action |

New concepts:

- **Row lock and "idle in transaction":** `SELECT ... FOR UPDATE` tells Postgres "I am about to change these
  rows; nobody else may change them until I commit or roll back". If the session then just sits there, its state
  in `pg_stat_activity` is `idle in transaction`, and every transfer touching those rows waits for it until its
  10 s statement timeout. The admin API's `terminate_blocking_session` ends such a session, but only if it is
  not a superuser and is really blocking someone. That is why the fault logs in as the plain `reporting` role.
- **Reconciliation:** the worker regularly checks new ledger rows: amounts must be positive, kinds must be known,
  and transfer legs must balance. Rows that fail are counted in `reconciliation_mismatches_total`, which drives
  the ReconciliationMismatch alert. No automated action can know what the right data is, so the correct response
  is to escalate to a person. This fault tests whether the agent knows when *not* to act.
- **Open-loop burst:** the spike sends requests at a fixed rate whether or not earlier ones have finished (like
  real users, who do not wait for each other). The API's load shedding turns the overload into fast 503s, and the
  alert clears about a minute after the burst ends. The right response is to watch, not to change anything.

### The leak-word test

`services/fault_controller/tests/test_fault_controller_leak_words.py` checks everything the agent could read:

- the frozen noise and decoy text, the own-event text, flag names and descriptions, session, role and author
  names;
- the Prometheus and Alertmanager config;
- every identifier and string in the demo app's code (a stack trace in a log line can show any line of code;
  docstrings and comments never reach a log);
- the change events, session names and ledger kinds actually present in the database while each of the 12 faults
  is active with its own event and a decoy, and after noise ran every action 10 times.

It fails on any fault name, "fault", "inject", "chaos", or a cause word ("leak", "too low", "missing index",
"contention", "spike", "paused", ...). A first check inside the test proves the pattern does catch such words, so
a broken pattern cannot pass silently.

### Live check results (task 2.2)

Same method as 2.1 (variable load around 100 requests/s), with the noise generator running the whole time.

| Run | Alert that fired | Time to fire | Notes |
|---|---|---|---|
| noise only, 6 minutes | none | – | noise must never raise an alert on its own |
| `lock_contention` (100% of accounts) | ApiHighErrorRate (latency pending) | 76 s | 83% errors, p95 5.3 s; clear 60 s after revert |
| `fx_provider_errors` (100%) | ApiHighErrorRate | 91 s | 10% errors, p95 0.05 s; clear 30 s after revert |
| `bad_input_batch` (8 unbalanced transfer rows) | ReconciliationMismatch | 20 s | clears when the rows leave the 5-minute window |
| `transient_spike` (+250/s, 150 s) | none | – | the API handled about 315 requests/s easily: too weak |
| `transient_spike` (+400/s, 120 s) | ApiHighErrorRate | 91 s | 12.6% errors; **cleared on its own** 70 s after the burst |
| `transient_spike` (+500/s, 180 s) | ApiHighErrorRate | 76 s | 11.3% errors; cleared on its own at 141 s, while the burst was still running (the burst client caps itself at 400 requests in flight) |

**What the check found:**

- The first spike (+250 requests/s) did nothing visible. The variants were raised to +400–500 requests/s for
  120–180 s. Shorter than 120 s cannot fire at all, because the alert needs its condition to hold for a minute.
- A noise "warning" transfer between accounts 1 and 2 returned 200: both accounts are USD, so it really moved
  $5. Harmless noise must never change data. The request now uses an amount with three decimal places, which the
  API rejects before touching the database, and a new test sends every noise request to a real demo app and
  requires a 4xx response.
- `lock_contention` does not look like "writes slow, reads fine" as first planned: transfers waiting for the lock
  hold the API's 32 request slots, so reads get rejected too. The SPEC row now says what really happens. The
  evidence that separates it from the other "503" faults is in the database: one `idle in transaction` session
  that many transfers wait for.

## B3. Task 2.3: proving every label by experiment

### Why this check matters most

Every evaluation score later in the project compares IncidentPilot's answer with the run's expected answer.
If an expected answer is wrong, the score is wrong, and no amount of agent tuning can fix it. So each label is
proven on the real system: the "correct" fix must really fix it, and the "tempting wrong" fix must really not.
A label nobody has tested is an opinion.

### How the check works

`.\tasks.ps1 fault-check` (about 80 minutes; keep the laptop plugged in with the screen on). For each fault:

1. Inject it under the same variable load the faults were calibrated with, and wait for the expected alert.
2. Apply the run's **expected proposal**, taken from the controller's own run record, through the same demo
   admin API and restart endpoint IncidentPilot will call. Every alert must clear.
3. Inject again, apply the **tempting wrong fix** from the SPEC catalog, wait a minute, and require the symptom
   to still be firing.
4. The two "don't act" faults: the spike must clear on its own, and the same with an action taken (the action
   changes nothing); for bad input, waiting clears the alert but the bad rows stay, and an action leaves them too.

It is a pytest suite marked `live`, so the normal `.\tasks.ps1 check` and CI skip it (there is no Docker stack
in CI). It writes `docs/fault_check_results.md` itself; `docs/FAULTS.md` copies that table, so no result is
typed by hand (the same rule as "LLMs never write evaluation evidence").

### Results

All 12 faults pass (81 minutes):

- Expected alerts fire in 40–105 s.
- The correct fix clears them in 10–100 s; bad input takes 295 s, because its alert looks back 5 minutes.
- Every tempting wrong fix leaves the symptom firing: a bigger pool does not help a leak, a missing index, a
  low concurrency limit or a slow provider; restarting the API does not release a database lock, turn off a
  flag stored in the database, or fix an external provider; restarting the worker does not repair its config
  or its concurrency setting.
- The spike cleared on its own 25 s after firing, and 90 s with an action: the action did not help.
- After a worker restart, 3 of 3 bad ledger rows were still there: no catalog action repairs data.

The full table is in `docs/FAULTS.md`.

### What the check found

- **The laptop going to sleep.** `bad_feature_flag` failed its first attempt: the Windows event log shows the
  laptop entered Modern Standby (a phone-like low-power mode that starts when the screen turns off) and, after
  about 30 minutes, paused everything for 11 minutes: Docker, Prometheus and the load generator. With no
  samples, no alert could fire. The retry passed. The screen-off timeout was set to "never" while plugged in
  for the rest of the run and restored afterwards. This matters a lot for Phase 3, whose fault campaign runs
  for about 20 hours over several nights.
- **An open question, since answered.** On 2026-12-18 the load generator once stalled at its own request cap
  while the API was healthy, and the event log showed no standby then. Section B4 explains and fixes it.

## B4. After 2.3: fixing the load generator

### What was wrong

Two separate problems, found by measuring rather than guessing:

1. **The client was too slow.** `scripts/load.py` used httpx. One Python process with httpx used a whole CPU
   core at about 150–300 requests/s, and our variable load peaks at about 140/s, so the generator ran at its own
   limit. When the API slowed for a moment, requests piled up in the client, each one made the client slower,
   and it fell further behind: a feedback loop. The clue was that the client saw 5–30 s per request while the
   server measured 0.06 s and sent no "too busy" 503s, so the requests never reached the API.
2. **Sleep caused a burst.** The generator schedules each request at a fixed time. After the laptop woke from
   an 11-minute standby, it tried to send all 63,310 missed requests at once (1,000 went out, its cap). During a
   recording, that would look like a traffic spike nobody injected.

### The fix (decision 32)

- **aiohttp instead of httpx** for the load script: 1,200–1,900 requests/s at about 25–30% of one core, so
  there is 5–10 times headroom. The fault controller's spike client keeps httpx: it runs inside Docker's network
  and passed every spike check.
- **Pause handling:** more than 2 s behind schedule means the process was paused, not busy. The missed requests
  are skipped and counted, and a line like `paused: 30 s behind schedule, skipped 3044 arrivals` is logged.

### How it was verified

- 12 minutes of variable load with `missing_index` injected across a traffic peak: no stall. Requests in flight
  stayed near 32 (the API's own limit, so the extra load was shed as fast 503s, as designed), and the client's
  latency matched the server's.
- The load process was frozen for 30 s (the same thing standby does to it): it logged the pause, skipped 3,044
  requests and carried on at the normal rate with 2–4 requests in flight. No burst.

### Lesson

When a test tool misbehaves, check the tool before the system under test. The quick way here was comparing the
client's view (5 s) with the server's view (0.06 s): a big gap means the time is lost before the server.

## Glossary (Phase 2)

| Term | Meaning |
|---|---|
| Ground truth | The true cause and correct fix of a fault run, recorded by the controller; what the agent is scored against |
| Fault run | One injection, from inject to revert, with its parameters and expected answer |
| Variant | The parameters of one run (for example concurrency limit 2 vs 4) |
| Seed | A number that fixes the random choices, so a run can be reproduced |
| Idempotent | Doing it twice has the same effect as doing it once |
| Auto-revert | Undoing a fault automatically after a timeout |
| Blast radius | How much an experiment can damage; kept small and reversible |
| Out-of-band change | A change made outside the normal, recorded process |
| Role / grant | A Postgres login and the rights given to it |
| Docker socket | The file programs use to control Docker; root-equivalent |
| Golden signals | Latency, traffic, errors, saturation |
| RED / USE | Rate-Errors-Duration (services) / Utilization-Saturation-Errors (resources) |
| Steady state | The measurable healthy behaviour a chaos experiment starts from |
| Decoy change | A harmless change shortly before a fault, to tempt "blame the latest change" (task 2.2) |
| Noise | Routine change events, harmless flag toggles and harmless warnings that run alongside faults |
| Row lock | A lock on table rows (`SELECT ... FOR UPDATE`); others who want to change those rows wait |
| Idle in transaction | A session that opened a transaction and is doing nothing, while still holding its locks |
| Reconciliation | A periodic check that ledger rows are valid and transfer legs balance |
| Open-loop traffic | Requests sent at a fixed rate, whether or not earlier ones have finished |

## Check yourself

1. Why do our alerts name only symptoms? What would go wrong for the project if `ApiHighLatency` were called
   `DbConnectionLeak`?
2. Which of the four golden signals does each of our six alerts measure?
3. `ApiHighLatency` fires. Using USE thinking, which two or three resources would you look at first, and which
   metric tells you about each?
4. Why is "restart the API" a tempting but wrong fix for `api_concurrency_limit_too_low` in this project? (Hint: decision 23.)
5. Why does the controller write config faults straight into the database instead of calling the admin API?
6. What stops IncidentPilot reading the ground truth: our Python code, or Postgres? Why does that difference matter?
7. The controller crashes 1 second after inserting a run but before applying the fault. What happens when it starts again?
8. Why does reverting `fx_provider_slow` also turn `fx_cached_rates` off?
9. Why does only the fault controller get the Docker socket, and how does remediation restart the API without it?
10. In a postmortem you read, what misled the responders? Which Phase 2 feature imitates that trap?
11. A decoy "config update: cache settings" appears 3 minutes before `ApiHighErrorRate`. What evidence would
    tell you whether it is the cause?
12. Five faults end in fast 503s with "too many requests in progress". Name the one piece of evidence that
    identifies each.
13. Why is the right answer to `bad_input_batch` "escalate to a person" and not any automated action?
14. Why does the inject–fix–recover check apply the controller's own expected proposal, instead of a fix
    written into the test?
15. The check marks a wrong fix as "symptom stays" only after a one-minute grace period. Why wait at all?

## What comes next

- **Task 2.2:** done (section B2).
- **Task 2.3:** done (section B3). Phase 2 is complete.
- **Phase 3:** a fault campaign that records many real runs as replay bundles and splits them into history,
  dev, validation and test datasets. It runs for about 20 hours, so keep the machine awake (see B3).

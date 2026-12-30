# Decision log

Each entry: date · decision · why · alternatives considered.

1. **2026-12-17 · Hybrid LLM.** OpenRouter `openai/gpt-6-luna` for agent reasoning; Ollama locally for embeddings and offline fallback.
   Why: 16 GB RAM with an integrated GPU cannot reliably run a tool-calling 7–8B model beside the container stack.
   Alternative: fully local Ollama (slower, weaker tool calling).
2. **2026-12-17 · No Node API gateway.** React calls FastAPI directly. Why: fewer moving parts for a solo build. Alternative: Node + Express gateway.
3. **2026-12-17 · Langfuse Cloud free tier.** Why: self-hosted Langfuse needs ClickHouse, Redis and MinIO (too heavy for 16 GB).
4. **2026-12-17 · MCP scope.** Build 3 servers (metrics, logs, remediation) and consume 1 third-party server (chosen in Phase 4). *Superseded by 15.*
5. **2026-12-17 · Start with 3 live fault types:** API down, latency / DB connection pool exhaustion, batch job failure. More only after the end-to-end demo works. *Superseded by 14.*
6. **2026-12-17 · Deterministic dataset labels.** Ground truth comes from scenario specs and the fault controller, never from an LLM. *Refined by 16.*
7. **2026-12-17 · uv workspace.** One lockfile, one package per service.
8. **2026-12-17 · Python 3.12 pinned.** Why: widest library support (LangGraph, MCP SDK, Qdrant client); 3.15 is too new for some wheels.
9. **2026-12-17 · Code quality gate = ruff (lint + format) + mypy strict + pytest**, run via `.\tasks.ps1 check`.
10. **2026-12-17 · Playwright MCP (`@playwright/mcp@0.0.87`, pinned, `--isolated`)** for the coding agent to test UIs in a real browser.
    Note: it verifies behaviour in the browser (dashboard, Grafana, API docs pages); code quality itself is enforced by decision 9.
11. **2026-12-17 · Local models are Qwen.** Embeddings: `qwen3-embedding:0.6b`. Offline fallback LLM: `qwen3:4b`.
    Why: Qwen 3 supports tool calling in Ollama (Gemma 3 does not natively), and a 4B model fits beside Docker on 16 GB.
    Alternatives: `embeddinggemma`, `nomic-embed-text`; `gemma3:4b` (no native tool calling). No Ollama account needed for local models.
12. **2026-12-17 · WSL2 capped at 8 GB RAM / 6 CPUs / 4 GB swap** via `C:\Users\<user>\.wslconfig`, leaving room for Windows and Ollama.
13. **2026-12-17 · LangGraph orchestrates; LangChain only as thin adapters.** Agents are plain LangGraph nodes; `langchain-core` types plus ChatOpenAI (OpenRouter) and Ollama classes are used for model access and Langfuse callbacks.
    Why: LangGraph gives typed state, Postgres checkpoints and `interrupt` for approval; LangChain agent executors hide the loop that the harness must limit and audit.
    Alternatives: full LangChain agents (less control), custom loop (reinvents checkpoints). Current `llm.py` (httpx) stays until Phase 5, then moves behind the adapters.
14. **2026-12-18 · Symptom-based alerts and a 12-fault catalog with confusable groups** (supersedes 5).
    Alerts name what users feel (`ApiHighLatency`, ...), never a cause. Five faults share the latency symptom, three
    share the error symptom, and two faults have "escalate" or "do nothing" as the correct answer (catalog in `docs/SPEC.md` 5.4).
    Why: with three faults and cause-named alerts, an alert-name lookup would score near 100% and the benchmark would prove nothing.
    Every label is backed by an automated inject–fix–recover check instead of expert judgment.
    Alternative: keep 3 faults (too easy); hand-written incidents (no domain expert available).
15. **2026-12-18 · Four MCP servers: metrics, logs, platform (read-only), remediation** (supersedes 4), plus one third-party server.
    New discriminating tools: `get_endpoint_breakdown`, `get_dependency_health`, `get_service_config`, `get_db_activity`.
    Tool logic reads through a data-source interface with live and replay implementations, so offline and live tool outputs match.
    Why: the latency faults cannot be told apart without these tools; separating read-only platform tools from remediation keeps write access in one server.
    The servers may share one container to save RAM.
16. **2026-12-18 · Evaluation data comes from recorded real fault runs** (refines 6).
    A campaign runner injects fault x variant x noise seed, records the raw data every tool would read (a replay bundle),
    and stores the label separately. Splits are by seed group; `lock_contention` is held out and appears only in test.
    Why: real telemetry from the real app removes the "LLM writes the evidence and an LLM solves it" circularity.
    Bundles are git-ignored and published as a release asset; manifests and checksums are committed.
    Alternative: LLM- or template-generated evidence (circular, less realistic).
17. **2026-12-18 · LLM-written content is limited and uses a different model family.** OpenRouter generator models
    (for example DeepSeek or Qwen; exact id pinned in Phase 3 after a 10-item cost pilot) write runbooks, readable
    history reports from recorded history runs, and noise text. A second model reviews runbooks for answer leaks.
    An LLM judge from a third family grades report wording only; accuracy is scored by exact label match.
    Why: reduces shared habits between generator and solver. LLMs never write evidence or labels.
18. **2026-12-18 · No Docker socket in the remediation path.** Remediation actions call the demo app's admin API
    (API key, catalog actions only). `restart_service` calls a narrow restart endpoint in the fault controller
    (separate API key, allowlist `api` and `worker`). Only the fault controller mounts the Docker socket.
    Why: socket access is effectively root on the host. Alternatives: a socket proxy (filters API sections, not
    specific containers, as far as known; verify if revisited), a separate ops service (more RAM).
19. **2026-12-18 · Grafana dropped; Loki optional.** The dashboard and Langfuse cover visualisation. If Loki and
    Promtail are too heavy or fail on Windows, the logs tools read the demo app's JSON log files directly (record it here when chosen).
20. **2026-12-18 · Evaluation design: baselines, ablations and uncertainty.** Majority class, alert-name lookup,
    blame-latest-change, LLM without tools, agent without RAG, agent without discriminating tools, full agent.
    Each case run 3 times; 95% Wilson intervals; results per fault and group; held-out fault reported separately;
    test split of about 60 runs. Why: the baseline gap is the evidence that the agent investigates rather than looks up.
21. **2026-12-18 · CI from Phase 1.** GitHub Actions runs ruff, mypy and pytest on every push; Phase 7 adds an offline eval subset.
22. **2026-12-18 · Optional Phase 9: improvement agent, not self-modifying code.** After an evaluation batch it groups
    dev-split and live failures into patterns, reports them to the owner, and proposes changes limited to new prompt
    versions, runbooks, tool descriptions and allowlisted settings. Each proposal must beat the current version on the
    validation comparison; it is opened as a PR and merged only by the owner. Protected paths (harness, approvals,
    remediation, fault controller, ground truth, datasets, evaluation runner, CI, AGENTS.md) are enforced by a CI check.
    Why: autonomous code self-repair would tune on evaluation data and could weaken safety code to pass runs.
    Alternatives: no improvement loop (less to show); fully automatic self-modification (rejected for the reasons above).
23. **2026-12-18 · Demo app runtime config lives in Postgres.** Pool size, pool timeout and worker concurrency start
    from env and are overridden by `service_config` rows; flags live in `feature_flags`. The API applies admin changes
    at once and polls for direct database changes. Admin work uses a separate 2-connection control pool.
    Why: a restart must not silently undo a config fault (otherwise "restart" would be a real fix for every config
    fault), and a fix must still apply when the request pool is exhausted. Alternative: env-only config (restart reverts it).
24. **2026-12-18 · Tests use the real Postgres, the Starlette test client on `httpx2`, and the pydantic mypy plugin.**
    Demo app tests run against a throwaway `demo_app_test` database created per test session, so SQL, locks and
    migrations are tested for real (CI will need a Postgres service, Phase 1.3). Starlette deprecated `httpx` for its
    test client in favour of `httpx2` (dev dependency only). The pydantic mypy plugin lets `Settings()` read required values from env.
25. **2026-12-18 · Logs: JSON files on a shared volume, shipped by Grafana Alloy; separate metric registries.**
    The API and worker write JSON log lines to stdout and to files on the `app_logs` volume; Alloy tails the files
    and pushes them to Loki with `service` and `level` labels. Promtail is not used: Grafana deprecated it in favour
    of Alloy, and its Docker discovery needs the socket (decision 18). The FX stub plays an external provider, so its
    logs and internals are not collected; the API observes it through `dependency_*` metrics. The API (`:8001/metrics`)
    and worker (`:8004/metrics`) export separate registries, so neither publishes the other's metrics as zeros.
    Alternatives: Docker Loki logging driver (a plugin install on the host), reading log files from the MCP server only (no LogQL).
26. **2026-12-18 · Alerts are API-wide, the load is open-loop and sized to the API's CPU.** `ApiHighLatency` and
    `ApiHighErrorRate` aggregate all endpoints and carry only `service` and `signal` labels, so an alert says "the
    API is slow", never where or why; finding the endpoint is the agent's job. Alertmanager reads its webhook URL
    from a file that Compose fills from `ALERT_WEBHOOK_URL`. `scripts/load.py` sends Poisson arrivals at a target
    rate from a seed (no Locust). The API is one uvicorn process and saturates one CPU core at about 200 requests/s;
    past that a queue of open connections can make throughput collapse and not recover (a metastable failure), so
    the default variable profile peaks at about 140/s, 175/s in bursts. Alternatives: per-endpoint alerts (they
    would hand the agent the location), several uvicorn workers (per-process metrics need a multiprocess setup).
27. **2026-12-18 · The demo API sheds load past 32 requests in progress, and Postgres is limited to 2 CPUs.**
    Found in the 1.4 index test. At a steady 100 requests/s, dropping `ix_transactions_account_created` did not
    show up as latency: within about two minutes the API locked up, `ApiUnavailable` fired instead of a latency or
    error alert, and recreating the index did not bring it back (the container had to be restarted). Two causes:
    (1) the API kept queueing requests for its worker threads long after their clients had given up (some were
    answered after 240 s, memory reached 368 of 384 MB, health checks waited behind them); (2) the sequential
    scans took Postgres to about 520% CPU, nearly the whole 6-CPU Docker VM, so requests also queued before
    reaching the app, out of sight of its metrics. Fix: an async router dependency (`deps.admit`) answers 503 at
    once when more than `MAX_IN_FLIGHT_REQUESTS` (default 32, below the 40 worker threads) are in progress, logged
    with `rejected` and visible in `http_requests_in_flight`; `/health`, `/metrics` and `/admin/*` are never shed,
    so scrapes and remediation reach an overloaded API. Postgres gets `cpus: 2`, so an expensive query plan
    saturates the database, not the machine. Result (same test): transactions p95 16 ms → about 1.4 s, about 45% of
    requests shed, `ApiHighErrorRate` firing 80 s after the drop, the API reachable throughout, and recreating the
    index through the admin API recovering it within 30 s with no restart. Alternatives: a lower load rate for this
    fault (fragile, near the collapse point), several uvicorn workers (per-process metrics), or treating "restart
    the API" as part of the fix (it hides the real cause and makes the fault non-recoverable by its own fix).
28. **2026-12-18 · Fault controller channels, privileges and run rules.**
    (1) Docker: the controller calls the Docker Engine API over the mounted socket with `httpx` (no Docker SDK) and
    finds containers by their Compose labels. It runs as a non-root user in group 0, which owns the socket on Docker
    Desktop; its port is published on `127.0.0.1` only. (2) Config faults are written straight into the demo app's
    runtime config tables (`service_config`, `feature_flags`, `worker_config_versions`), not through the admin API,
    because the admin API records a precise change event on every call ("config update: db_pool_size=2"), which would
    name the cause and leave no room for task 2.2's "own change event about 60% of the time, worded neutrally". The
    app applies direct changes within 5 s. Reverts write no change event. (3) Demo database faults use the Postgres
    admin account: dropping an index needs the table owner, and the controller already holds the Docker socket,
    which is root-equivalent, so a narrower database role would not reduce what it can do. Its sessions are not
    pooled and are named `platform-ops`, so none lingers in `pg_stat_activity`. (4) Ground truth lives in schema
    `ground_truth` of the `incidentpilot` database, owned by role `fault_controller`; `eval_runner` gets `SELECT`;
    `incidentpilot_app` gets `CONNECT` only and is denied on the schema (tested, and checked on the live database).
    A one-shot `fault-setup` container creates the roles. Role DDL is composed client-side with `psycopg.sql` and
    run on the driver connection, so a failing statement never puts a password into an error message. (5) One
    fault is active at a time (partial unique index). Injecting the active fault again returns its run; a
    different fault gets 409. Reverting a finished run returns it unchanged. A run is recorded before the fault is
    applied, so a crash leaves an active run that startup cleanup reverts. (6) Variant parameters cover only the
    fault's strength or form (concurrency limit, FX delay 2–9 s, which worker config field breaks); start delay and
    traffic level belong to the Phase 3 campaign runner, which calls inject and drives the load. (7) Revert restores
    both the fault's target and the setting its correct fix changes (for example `fx_cached_rates`), so the next run
    starts from the same baseline. Alternatives: the admin API for config faults (always leaks the cause), the
    Docker SDK (a new dependency for three calls), a separate Postgres role with ownership of demo tables (no real
    privilege reduction next to the socket).
29. **2026-12-19 · `db_pool_too_small` replaced by `api_concurrency_limit_too_low`; `bad_feature_flag` widened.**
    The 2.1 live check (100 requests/s, variable load, peak about 140/s) found two faults that raised no alert.
    (1) `db_pool_too_small`: requests hold a connection for only 3–5 ms, so a pool of one connection served the
    peak with 0 errors and p95 0.07 s, including after a trial change that held the connection for the whole
    request (that change was undone because it did not help). No pool size gives this app a symptom. The replacement makes the API's in-flight limit (decision 27) a runtime setting,
    `service_config.max_in_flight_requests` (default 32), with an admin action `set_api_concurrency_limit` and a
    gauge `http_requests_in_flight_limit`. The fault sets it to 2–4 (from the seed), so the API returns fast
    503s at normal traffic. It keeps the pairing the pool fault was for: `db_connection_leak` and
    `missing_index` also end in "too many requests in progress" rejections, so the agent must notice that here
    latency and pool use stay low while requests in progress sit at a low ceiling. (2) `bad_feature_flag`: only
    quotes into CHF or JPY failed, about 4% of requests, under the 5% error alert. The v2 rounding now looks up
    both currencies, so any quote from or to CHF or JPY fails (measured peak 6.9–7.6%, alert after 106 s).
    Alternatives: a lower error-alert threshold (more false alarms for every fault), more traffic while the pool
    fault is active (the traffic change becomes a clue), or heavier database work per request (changes the
    baseline every other fault was calibrated on).
30. **2026-12-19 · Noise, own change events, decoys and the last 4 faults.**
    (1) Own change event: the 5 runtime-config faults and `missing_index` write one neutral event in 60% of runs
    ("config update: api settings", "config update: worker settings", "feature flag rollout batch applied",
    "database maintenance completed", actor `config-sync`); `api_down` and the external faults (lock, FX, bad
    input, spike) never do. Decoy: 30% of runs get one plausible change from a frozen list (for example "config
    update: cache settings"), timestamped 1–5 minutes before the run; it is written at inject time with an
    earlier `occurred_at`, so no start delay is needed. Both choices come from the run seed (overridable) and are
    stored in a new `context` column of the run record. (2) Noise (`POST /noise/start|stop`, seeded, every 60–240
    s): a routine change event (deploys of unrelated services, certificate rotation, scaling, quota tweaks), a
    real toggle of a flag no code reads (recorded in the admin API's own wording), or 1–3 ordinary bad client
    requests that each leave a warning in the API log. Stopping noise restores the flags without an event. All
    text is frozen in `noise_text.py`. (3) `lock_contention` holds `FOR UPDATE` locks on a drawn share of account
    rows from a plain, non-superuser login `reporting` named `reporting-batch`, so the admin API's
    `terminate_blocking_session` (which refuses superusers) can end it; the expected proposal carries that
    session's pid, filled in after the session starts. `fx_provider_errors` sets the stub's error rate to 80–100%.
    `bad_input_batch` writes 3–12 ledger rows reconciliation rejects (negative amount, unknown kind, or an unmatched
    transfer leg) from a session named `ledger-import`; revert deletes them. `transient_spike` sends an extra
    400–500 requests/s to the API from the controller for 120–180 s and then stops on its own (+250/s raised no
    alert; +400/s for 120 s fired the error alert, which cleared 70 s after the burst). (4) Leak-word test:
    change events, flag names and descriptions, worker config authors, session and role names, ledger kinds,
    alerting config, and every identifier and non-docstring string in the demo app (a stack trace can show any
    code line) are checked for fault names, "fault"/"inject" and cause words, both statically and while each fault
    and the noise are active. Alternatives: a delayed start so the decoy is written in real time (adds a pending
    run state; Phase 3 can still delay the inject itself), noise warnings logged by a new demo-app hook (a code
    path that exists only for noise), and a superuser lock session (cannot be ended by the catalog action).
31. **2026-12-19 · The inject-fix-recover check is a `live` pytest suite with a generated results file.**
    `services/fault_controller/tests/live/test_inject_fix_recover.py` runs against the running stack under the
    calibration load (`.\tasks.ps1 fault-check`, about 80 minutes). It is marked `live` and excluded from
    `.\tasks.ps1 check` and CI, which have no stack. The correct fix it applies is the run's own expected
    proposal from the controller, through the same admin API and restart endpoint IncidentPilot will use, so the
    check validates the label itself. Wrong fixes come from the SPEC catalog. Each scenario is retried once.
    The test writes `docs/fault_check_results.md`; `docs/FAULTS.md` copies that table, so no result is typed by
    hand. The stack client lives in `scripts/live_stack.py` (pytest's importlib mode cannot import from a
    conftest) and reads keys from the `.env` file, not the process environment, so a stale exported variable
    cannot shadow them. Alternatives: a standalone script (no per-fault pass/fail or retry structure), running
    in CI (no Docker stack there, and 80 minutes per push).
32. **2026-12-19 · The load generator uses aiohttp and skips arrivals missed during a pause.**
    `scripts/load.py` stalled under the calibration load: its httpx client used a whole CPU core at about
    150-300 requests/s, and the variable load peaks at about 140/s. When the API slowed briefly, requests piled
    up in the client, each one cost the client more, and throughput fell below the arrival rate (client p50 5 s
    while the server measured 0.06 s and shed nothing). Measured on this laptop against the demo API, aiohttp
    drives 1,200-1,900 requests/s at about 25-30% of a core. It is a dev dependency used only by the script.
    Separately, when the laptop sleeps, the open-loop schedule fell behind and sent every missed arrival at once
    (63,310 after an 11-minute standby, capped to a burst of 1,000). Now, more than 2 s behind schedule means
    "paused": missed arrivals are skipped, counted and logged. Alternatives: several httpx processes (more
    moving parts), a lower in-flight cap (hides the stall as drops), Locust (a framework for a 250-line
    script). The fault controller's spike client keeps httpx: it runs inside the Docker network and passed
    every spike check.
33. **2026-12-19 · The action catalog is a small shared package, `services/catalog` (`incident_catalog`).**
    It defines every remediation action: code, parameters with bounds, kind (change, escalate, monitor), and the
    HTTP route that executes it. It also decides when a proposal matches a label. The harness, the remediation
    MCP server, the datasets and the fault controller import it. It depends only on pydantic, so the fault
    controller image does not pull in agent or MCP libraries. Catalog bounds may be stricter than the admin API's
    (remediation never sets worker concurrency to 0); a test checks they stay inside them. The controller's
    expected proposals are now catalog `Proposal`s, which validate on construction. That exposed one gap: the
    `lock_contention` answer needs the blocking pid, which exists only after apply, so the expected answer
    columns are filled after apply and may be null in between (a run interrupted there is reverted and never
    labelled). Alternatives: the catalog inside `incidentpilot` or `mcp_servers` (heavy dependencies for the
    controller), or a copy per consumer (drift).
34. **2026-12-19 · Bundles record named query results as of `observed_at`; splits come from a seeded plan.**
    Details in `docs/DATASETS.md`. A bundle stores the result of a fixed, named set of PromQL queries over a
    30-minute window, evaluated by Prometheus while recording, plus logs, change events, config, and database
    activity samples. Nothing after `observed_at` (webhook + 60 s) is recorded, and replay treats it as "now".
    The named query set is the metrics server's allowlist in Phase 4, so live and replay run the same
    expressions; it is frozen before the full campaign. Splits are assigned in a seeded, shuffled plan before
    recording. Each plan row is a seed group, retried with the same seeds if discarded, so no seeds cross
    splits. Sizes: 77 history, 55 dev, 44 validation, 58 test (14 of them the held-out `lock_contention`).
    Alternatives: raw TSDB snapshots replayed through a Prometheus per bundle (exact, but tens of MB per
    bundle and a container per replay), raw samples with PromQL re-implemented in Python (parity risk),
    splitting after recording (retries could leak across splits).
35. **2026-12-19 · Prompt injection is contained by design, flagged, and measured; not blocked by a detector.**
    Agent-visible free text is untrusted: tools return it in typed fields (Phase 4), prompts fence it as
    evidence (Phase 5), and the harness flags instruction-like text in the audit log and approval view without
    blocking it (Phase 6). Phase 7 adds a live set with planted instruction lines from fixed templates and
    reports the follow rate. The real defence stays structural: per-agent allowlists, only the execution step
    may act, the action catalog, and human approval. Alternatives: a blocking classifier or LLM-based
    detector (easy to evade, false positives would hide real evidence), or nothing (no measured claim).

36. **2026-12-19 · The campaign runner owns the webhook, samples the database continuously, and waits for a
    quiet period before each inject.** The runner (`datasets/`, package `incident_datasets`) listens on
    127.0.0.1:8000, where `ALERT_WEBHOOK_URL` already points (IncidentPilot's port from Phase 5), so a bundle
    stores the exact payload IncidentPilot would get and the moment it arrived; Docker Desktop reaches a
    localhost-only listener through `host.docker.internal`, so no port is opened to the network. Postgres
    keeps no session history, so a background sampler reads `pg_stat_activity` and table counters every 10 s
    for the whole campaign, and the first inject waits until 10 minutes of samples exist. Runs follow each
    other, so before each inject the stack must stay healthy for 5 minutes: the minutes before the alert then
    show only this run and noise, while the older part of the window can hold an earlier, resolved incident,
    as a busy system would. Cost: about 5 more minutes per run, measured in the pilot. Alternatives: a gap of
    30 minutes between runs (clean windows, about 4 days of recording), or no gap (the previous fault's tail
    right before the alert). The banned-word list moved to `fault_controller/leak_words.py` so the leak test
    and the bundle leakage scan share it. The recorded query set gained `api_latency_p95_overall` (what the
    latency alert measures) and `process_cpu` (the only CPU signal the demo services export).
37. **2026-12-19 · Bundles keep every log line of the 30-minute window, gzip-compressed.** The demo API writes
    one access line per request, about 100 lines a second under load, so the planned cap of the newest 5,000
    lines held only the last 50 seconds and lost the onset. The runner now pages Loki forward 5,000 lines at
    a time and writes `logs.jsonl.gz`: about 90k lines, 36 MB raw and 2.4 MB compressed per bundle (about
    0.6 GB for the full campaign, git-ignored). Replay can then answer any log query live Loki could.
    Alternatives: a 1-minute log window (loses pre-incident evidence), or only warnings and errors for the
    window plus everything for the last 2 minutes (replay would no longer match live).
38. **2026-12-19 · The fault controller's traffic burst uses aiohttp.** In the pilot, `transient_spike` raised no
    alert twice: the httpx burst asked for +400 requests/s but delivered about +100-170/s, the same client
    limit decision 32 found in the load generator. With aiohttp the weakest variant (+400/s for 120 s)
    delivered about +430/s under the campaign load, fired `ApiHighErrorRate` after 76 s and cleared on its
    own about 50 s after the burst. Alternatives: a longer or larger burst with httpx (the client, not the
    burst size, was the limit), or several burst threads (more code for the same result).
39. **2026-12-21 · Baselines are fitted on history and scored on dev.** The phase file said the alert-name
    lookup is "learned on dev". Fitted and scored on the same cases, a lookup memorises near-unique keys: on
    the pilot, blame-latest-change scored 79% because each latest change text is almost unique per bundle.
    Leave-one-out removes that but distorts balanced data (majority class scores 0% instead of about 8%).
    Fitting on history matches the agent, whose RAG knows only history, and scores on unseen dev cases.
    History labels are already used for RAG reports, so no new label exposure. The pilot, which has no
    history split, is scored leave-one-out and is informative only. Alternatives: in-sample on dev
    (memorises), leave-one-out on dev (biased against majority), a hand-written change-to-cause rule
    (our own judgement would set the baseline's score).
40. **2026-12-23 · History-report generator pinned: `mistralai/mistral-5-flash-20261217`, reasoning effort
    medium, prompt `history-report-v2`.** Mistral is a different family from the agent's OpenAI model and the
    local Qwen fallback. The model sees an evidence digest built in code from the bundle (alert, changes in the
    hour before, config, indexes, metric summaries against the 5-minute quiet period, top warning and error log
    messages with counts, database session summaries) plus the label's cause and fix, never the raw bundle. A
    report is rejected and sent back once if it uses a number or quote not in the digest, a word saying the
    incident was staged, or a recording identifier. Chosen by a comparison on the 10 pilot runs, graded blind
    1-5 by `anthropic/claude-sonnet-5.6` (faithful / reasoning / useful), prompt v1:
    Mistral 5 Flash medium 10/10 accepted first try, $0.0012 and 17 s per report, 4.2 / 3.1 / 3.4;
    DeepSeek V4.1 Flash medium 8/10 first try, $0.0014, 16 s, 3.4 / 3.1 / 3.4; the same at high effort 9/10,
    $0.0026, 22 s, 3.7 / 3.1 / 3.4; MiniMax M3.1 Flash 6/10 accepted, 9 s, 2.8 / 3.2 / 3.3; DeepSeek V4 Pro
    7/10 accepted, $0.019, 33 s, 3.1 / 2.9 / 3.0. The grader's notes (invented times for team checks, causes
    restated rather than explained) led to v2: times only from the evidence, explain the mechanism with the
    metrics that changed most, no time for the wrong first guess. v2 pilot: 10/10 first try, $0.0013 and 19 s
    per report; the 4 graded before the daily budget ran out scored 4.0 / 3.0 / 4.0. Alternatives: high
    effort (twice the cost for +0.3 faithfulness), larger models (more expensive and not better here), Gemini
    (not reachable with this key during the test). Full tables: `datasets/reports/history_generator_comparison.md`.
41. **2026-12-23 · MCP transport: streamable HTTP, four servers in one process on port 8010.** The servers are
    mounted at `/metrics/mcp`, `/logs/mcp`, `/platform/mcp` and `/remediation/mcp` in one Starlette app and one
    compose service (`mcp-servers`, 192 MB limit, about 70 MB used, published on 127.0.0.1 only). HTTP lets the
    agent container reach them over the compose network and lets tests use the SDK's real client; one process
    keeps RAM low. Built with the official MCP Python SDK 2.4, where FastMCP is now called `MCPServer`
    (`mcp.server.mcpserver`); decision 15 still holds. Tool logic is a function of a source interface (live:
    Prometheus, Loki, the demo admin API's read endpoint, Postgres through the read-only `incidentpilot_app` role,
    which gets `SELECT` on `change_events` and `pg_read_all_stats`; replay: one Phase 3 bundle), so the
    equality test compares tool outputs on captured live data. Free PromQL is never accepted: `query_promql`
    takes a recorded query id, and label filters (validated names and values) are applied to the returned series,
    never put into a query. Until Phase 6 `execute_action` validates against the catalog and refuses every
    call; the server has no admin or restart client yet. Every call logs server, tool, source, outcome and
    time. Tests needing the stack are marked `stack` (`.\tasks.ps1 mcp-check`, out of `check`).
    Alternatives: stdio (each client starts its own server process, no shared service), one container per
    server (four times the base memory).
42. **2026-12-23 · Third-party MCP server: `pab1it0/prometheus-mcp-server` 1.6.2, read-only, no secrets.**
    Reviewed on 2026-12-23 (GitHub API figures):
    | Server | Licence | Last release · last commit | Open issues+PRs | Needs | Verdict |
    |---|---|---|---|---|---|
    | pab1it0/prometheus-mcp-server | MIT | v1.6.2 2026-08-03 · 2026-11-03 | 8 | Prometheus URL only | **chosen** |
    | crystaldba/postgres-mcp (Postgres MCP Pro) | MIT | v0.3.0 2025-05-16 · 2026-11-30 | 96 | DB password; SELECT on app tables for EXPLAIN | no |
    | github/github-mcp-server | MIT | v2.4.2 2026-12-22 · 2026-12-23 | 549 | GitHub token | no |
    | grafana/loki-mcp | none | v0.6.0 2025-07-02 · archived | 10 | Loki URL | no |
    The Prometheus server only sends `GET /api/v1/...` requests (source read at v1.6.2), marks all six tools
    read-only, and Prometheus here holds only the demo app's metrics (the fault controller is not scraped).
    It runs as compose service `prometheus-mcp`, image pinned by digest (`sha256:3c39213012...`), streamable
    HTTP on 127.0.0.1:8011, no `.env` values, no volumes, read-only filesystem, all capabilities dropped,
    no-new-privileges, 8 s request timeout, 128 MB limit (about 65 MB used). Postgres MCP Pro would need a
    database secret, read access to financial tables and adds little over `get_db_activity`; its last release
    is 19 months old. The GitHub server needs a token and would give the agent this repository, which holds
    the fault controller and the fault catalog (a ground-truth leak). Loki's is archived and unlicensed.
    Use: its results are system data and are treated as untrusted as a whole (it has no `untrusted_text`
    fields; its errors repeat the query and Prometheus's internal URL). It offers free PromQL, which our
    `query_promql` deliberately does not; the risk is query cost, bounded by the timeout, so the Phase 6
    harness gives its query and discovery tools (not `health_check`) to the investigation agent only, and
    Phase 7 can measure it as an ablation. **Cost guard:** a free range query can return about a megabyte
    (hundreds of thousands of tokens), so (1) the Phase 6 harness caps the size of every tool result before it
    reaches a model, for every server, and (2) no agent is given this server until that cap exists. The
    OpenRouter workspace limit of $1.00 a day is the last stop, not the plan. Tests:
    `test_mcp_servers_third_party.py` (pin and no secrets in compose; under `mcp-check`, the container is
    locked down, every tool is read-only and answers, no fault-controller metric).
43. **2026-12-23 · Prompt cost: four lossless savings; no cheaper per-step model, no AI prompt compression.**
    Owner's choice, to cut token cost without risking accuracy. Built into Phase 5 and enforced in Phase 6:
    (1) tools summarise in code before a model sees anything (already true of our MCP tools); (2) prompt
    caching: the fixed part of each prompt (instructions, tool descriptions) comes first and is byte-for-byte
    identical across calls, the changing part last; (3) compact JSON (no indentation, empty fields dropped);
    (4) later steps receive evidence ids with one-line summaries, not earlier tool output in full. Every agent
    step uses the same agent model (`openai/gpt-6-luna`). Rejected: a cheaper model for easy steps (may lower
    accuracy), and model-based compression such as LLMLingua (can drop the numbers a diagnosis rests on, adds a
    model, can break the untrusted-text fences of decision 35). Phase 7 reports tokens and cost per incident,
    including the share of cached input.
44. **2026-12-23 · Agentic RAG: Qdrant over REST, rank fusion, a sufficiency check, cited snippets.**
    One collection `knowledge` (1024-dimension `qwen3-embedding:0.6b`, cosine, keyword indexes on `doc_id`,
    `source_type`, `split`, `service`, `category`, `severity`, `alert`), called over its REST API with
    `httpx` (`incidentpilot.knowledge.store`; four calls, no `qdrant-client` to pin against the server).
    Contents: 42 runbook step chunks and 77 history reports, one chunk each (what was seen, cause, fix); the
    indexer refuses any report whose bundle is not in the history split, and the payload holds no root-cause
    code. Retrieval (`incidentpilot.knowledge.retrieve`): the evidence as one query plus up to 3 model-written
    queries (`openai/gpt-6-luna`, each covering a different part of the evidence), the alert's service as a
    filter (dropped when under 5 documents match), reciprocal rank fusion across queries, an "is this
    enough?" check that may add one more query, and an answer whose `[K1]`-style labels are mapped to chunk
    ids in code (labels with no snippet are removed and counted). Snippets are cut to 700 characters; fixed
    system prompts (`services/incidentpilot/prompts/knowledge/`), evidence fenced as data. Measured on the 55
    dev incidents with contexts built only from the alert and our MCP tools over replay
    (`datasets/reports/retrieval_dev.md`): recall@5 56% plain, 56% filtered, 67% rewritten, **85% agentic
    (74-92%)**, precision@5 59%, MRR 0.67, every answer cited, no invented label, $0.07 for 55 incidents.
    v1, which merged queries by raw similarity, scored 69% agentic: one off-target query could push out what
    the others agreed on. Dev was used for this tuning; validation is the unbiased check. Weak spots:
    `missing_index` 1/5 and `connection_leak` 3/5, whose evidence looks like other capacity problems; the
    agent must separate them by investigation. Prompt caching served 11% of input: the fixed prompts are
    shorter than the provider's cache minimum, so the saving grows with Phase 5's longer prompts.
    Alternatives: `qdrant-client` (a dependency for four calls), max-score merging (v1, worse), category
    filters (would hide reports of the same cause under another alert).
    Update 2026-12-24: re-run after the `api-unavailable.md` redraft and index rebuild: agentic recall@5 78%
    (43/55, 66%-87%) against 85% before. The redraft is not the cause: the model-free modes are identical,
    and none of the 10 incidents that changed (7 lost, 3 gained) has the `ApiUnavailable` alert (agentic
    search uses only the alert's own runbook). It is run-to-run variation in the model-written queries,
    largest for `dependency_slow` (5/5 then 2/5). Agentic recall on dev is therefore 78-85%; Phase 5 should
    expect this spread, and Phase 7 measures it on validation.
45. **2026-12-23 · Runbooks: generated from neutral inputs, leak-reviewed by a second family, checked in code.**
    Six runbooks in `docs/runbooks/`, one per alert, written as decision trees by the history-report generator
    (`mistralai/mistral-5-flash-20261217`, reasoning medium, prompt `runbook-v1`, `scripts/draft_runbooks.py`).
    The generator sees only the alert, a plain description of the platform written without reference to any
    fault, the tool list read from our MCP servers and the action catalog; never fault names, labels or bundles.
    `anthropic/claude-sonnet-5.6` reviews each draft for answer leaks (a usual or likely cause, a symptom-to-fix
    shortcut, staging words, instructions to an AI, actions outside the catalog), and code checks that every
    quoted name is a real tool, parameter, query id or action and that no staging word appears. A failing draft
    goes back once. Result: 6 of 6 accepted, 5 on the first draft; $0.066; log `docs/runbooks/review_log.json`.
    Tests: one runbook per alert with matching metadata, real names only, escalation and monitoring covered, no
    fault code anywhere. Severity is ours (critical for availability, medium for backlog, high otherwise): the
    alert rules carry none. The owner reads them for clarity. Alternatives: hand-written runbooks (our knowledge
    of the faults would leak into them), the agent's own model family (shared habits, decision 17).
    Update 2026-12-24: prompt `runbook-v2` adds one general rule (a stopped service may write no logs; tell
    "up but failing" from "not running" by health scrapes, refused connections and logs that stop). The owner
    noted that `api-unavailable.md` allowed a restart only when logs showed a local fault, which a silent,
    stopped process can never satisfy. Only that runbook was redrafted (accepted first try, $0.0089).
46. **2026-12-24 · Model access through LangChain adapters; `llm.py` wrapped, not rewritten.**
    Applies decision 13. `langchain-core` 1.9.6, `langchain-openai` 1.8.11 (`ChatOpenAI` pointed at OpenRouter) and
    `langchain-ollama` 1.2.0 (`OllamaEmbeddings`, and `ChatOllama` with `qwen3:4b` as the offline fallback of
    decision 1). Agents get a LangChain chat model from `chat_model()`; `LLMClient` keeps its text-in, text-out
    interface for the knowledge base, now running on the same adapters, so Phase 4 code is unchanged. Checked live:
    the request body sent to OpenRouter is the same as before (including `usage.include`, so cost and cached
    tokens still come back), and embeddings are bit-for-bit identical, so the Qdrant index did not need rebuilding.
    Adapter retries are off (`max_retries=0`): the Phase 6 harness owns retries so it can count and audit them.
    Alternatives: rewrite every caller onto LangChain messages (more churn for no gain); keep the httpx client
    for the knowledge base and add adapters only for agents (two code paths, and Langfuse in Phase 7 would miss
    the retrieval calls).
47. **2026-12-24 · Workflow graph: routing in code, an `escalate` node, Postgres checkpoints in IncidentPilot's own schema.**
    `langgraph` 1.3.6 and `langgraph-checkpoint-postgres` 3.3.0. `IncidentState` is a Pydantic model; evidence and
    timeline use add-reducers, so a node returns only its new items. Every routing choice is a plain function of the
    state, never a model call: diagnose returns `enough_evidence`, and the graph loops back to investigate at most
    `MAX_INVESTIGATION_LOOPS` (2) times; confidence below `ESCALATION_CONFIDENCE` (0.6, a starting value that Phase 7
    tunes on validation) goes to `escalate`; so do an agent that sets `escalation_reason` (for example after a failed
    parse) and an `escalate_to_human` proposal. `no_action_monitor` skips approval and goes to verify. The outcome
    (`resolved`, `closed_no_action`, `escalated`) is computed in code from the proposal kind and the verification,
    not chosen by an agent. Approval is a placeholder node until Phase 6 adds the interrupt and the execute step,
    so nothing is executed in Phase 5. Checkpoints go to schema `workflow` of the `incidentpilot` database, owned by
    `incidentpilot_app` and created by the existing database setup step; IncidentPilot keeps its least-privilege
    login (still denied `ground_truth`, checked live). The checkpoint serializer is given an explicit allowlist of the
    state classes: LangGraph's default rebuilds any class named in a checkpoint, which would let anyone able to write
    those tables run code in the workflow. Alternatives: let the diagnosis model choose the next step (unbounded and
    hard to test); connect as the Postgres superuser (simpler, breaks least privilege); a separate database
    (more setup for no extra isolation).
48. **2026-12-24 · Agents: JSON answers checked in code, a tool-calling investigation, fences everywhere.**
    Six agents in `services/incidentpilot/src/incidentpilot/agents/`, prompts in `prompts/<agent>/v1.md` plus a shared
    untrusted-data rule (`prompts/shared/untrusted-v1.md`). **Structured output:** JSON mode and Pydantic
    validation, plus a check in code (diagnosis: every evidence id and citation must exist; remediation: the
    catalog's own `Proposal` validator); a failure is sent back once with the problems listed, a second failure
    sets `escalation_reason`. JSON mode rather than provider-side schemas, so the local Ollama fallback works the
    same way. **Investigation** is a real tool-calling loop: the model chooses among the metrics, logs and
    platform tools (bound as function specs read from the MCP servers, sorted, so the tool list is part of the
    cached prefix), at most 8 model turns and 10 tool calls per round, and ends with a `finish_investigation`
    tool that gives each result a one-line summary. Tool results enter the conversation fenced and in compact
    JSON; later steps see only ids and summaries (decision 43). A tool outside the allowlist is refused, not
    called. **Remediation** reads the catalog once through `list_actions` (its only tool) into the fixed prompt
    part. **Knowledge** is the Phase 4 retriever fed the evidence summaries. **Verification** in replay calls no
    model and reports recovery as not observed (a recording ends at the alert); live, it re-measures and the
    model judges. **Report** is written in code, so it cannot add claims. Every model call is recorded in the
    state (`llm_calls`: agent, prompt version, model id, tokens, cached tokens, cost). Fencing: one module
    (`incidentpilot.untrusted`) escapes text that would open or close a block; the Phase 4 knowledge prompts now
    use it too (prompt files unchanged). Prompts pass the leak-word test. First real runs on three dev bundles
    (replay): $0.0055, $0.014 and $0.0055 per incident (the first took 74 s); prompt caching served up to 60% of the
    investigation's input by its third turn. Seen for Phase 7 tuning: on a backlog incident the diagnosis named
    the mechanism (worker concurrency 0) but the proposal was `restore_worker_config` rather than
    `set_worker_concurrency`. Alternatives: LangChain agent executors (hide the loop the harness must limit,
    decision 13), provider structured output (not available on the Ollama fallback), a fixed tool sequence as in
    Phase 4's evaluation (not an investigation), a model-written report (could state what the evidence does not).
49. **2026-12-24 · API, incident index and long-term memory.** FastAPI on the host at 127.0.0.1:8000 (where
    Alertmanager's webhook already points, decision 36), not a container yet: it needs only Postgres, Qdrant, the
    MCP servers and the model, all reachable from the host. `POST /alerts` opens one incident per firing episode
    (fingerprint and start time, unique in the `incidents` table), so Alertmanager's repeat notifications and
    resolved notifications open nothing. Incidents run in one background worker thread, one at a time, to bound
    laptop load and model spend; each run builds its model, tools and Qdrant client and closes them afterwards.
    `GET /incidents/{id}` reads the state straight from the checkpoint. **Long-term memory** is a code step
    after the report (`remember`), which stores a resolution only for a live incident with
    `LONG_TERM_MEMORY_WRITES` on, outcome `resolved`, approval `approved` and an observed recovery: a row in
    `workflow.resolutions` and a Qdrant chunk `verified_resolution` (split `live`). Nothing is stored before
    Phase 6, which adds approvals. Retrieval now searches history reports and verified resolutions together;
    an index rebuild re-adds the stored resolutions from Postgres, so it never erases memory. **No label
    access** is tested two ways: importing every runtime entry point in a fresh interpreter loads no
    `fault_controller` or `incident_datasets` module, and no runtime source file names a label file or the
    ground-truth schema (`incidentpilot.evals`, the evaluation runner, is excluded). **Real-model checks**
    (`.\tasks.ps1 agent-check`, marker `agents`, out of the default check because it costs money): three dev
    bundles end to end, and a run killed after its investigation that a new process finishes from the
    checkpoint without repeating earlier steps; 4 passed in 5 minutes for $0.028. A live smoke test (a sample
    alert with no fault active) went through the API and the live MCP servers: two extra investigation rounds,
    confidence 0.42, escalated, $0.011. Seen for Phase 7: the same latency bundle gave `set_feature_flag` in one
    run and `escalate_to_human` (confidence 0.92) in another; remediation escalates more than it should.
    Alternatives: run the API in a container (needs host networking for the MCP servers and the model, and
    rebuilds on every change during Phase 5-6), FastAPI background tasks (no limit on concurrent incidents),
    memory written by the report agent (mixes reporting with a guarded write).
50. **2026-12-24 · Low-confidence escalation records a proposal; Phase 5 closing check.** When the
    diagnosis is too unsure to act on (confidence below 0.6) or the remediation agent gives up, the
    `escalate` step now sets the proposal to `escalate_to_human`, with the reason as its rationale. Before,
    the incident was escalated with no proposal, so a person saw a diagnosis but no decision, and the
    Phase 5 criterion ("a cited diagnosis and a proposal" for every fault) failed for `bad_feature_flag`
    (confidence 0.58). Every diagnosed incident now ends with a catalog decision that Phase 6's approval
    screen can show; an incident that fails before diagnosis still has none. **Closing check**
    (`scripts/phase5_closing_check.py`): starts the load and the API (memory writes off), then for each
    fault injects it, waits for the incident Alertmanager opens, waits for the workflow and reverts. It
    checks structure only; the controller's expected action is printed beside the proposal for
    information and never reaches IncidentPilot. 11 of 12 passed first time; after this change the
    re-run of `bad_feature_flag` passed with `set_feature_flag` at 0.80 (so the new path was not exercised
    live; a unit test covers it). 12 of 12, about one hour, $0.15. 10 of 12 proposals match the
    expected action; `missing_index` and `transient_spike` were escalated instead (Phase 7). Gap found:
    an incident whose API process stops mid-run stays `running`; the API should resume unfinished
    incidents from their checkpoint on start (Phase 6). Alternatives: lower the threshold (hides
    uncertainty), re-run until it passes (hides the gap).
51. **2026-12-25 · Pause and resume for live incidents.** An incident that stops for any reason pauses with
    its progress saved and continues from its last saved step, instead of failing or starting again. Status
    `paused` carries a reason and a resume rule: model unavailable, rate-limited or out of daily budget, and
    tool server down, resume automatically on a back-off (1, 5, 15, then every 30 minutes, or at the budget
    reset); the incident's cost or token budget and the step limit pause and ask a person, who allows more or
    hands the incident over (this is how the phase's "escalate to a human" breach rule is met without
    throwing the work away; the step limit exists to stop runaway loops, so a person decides whether more
    steps are worth it); approval uses the LangGraph interrupt; a person can pause and resume; after a crash
    the API resumes queued and running incidents on start. Each investigation turn becomes its own
    checkpointed step, so a resume repeats at most the one call that was cut off (today the investigation is
    one step of up to 8 model turns). A resumed live incident records how long it was stopped, diagnosis is
    told the evidence age, verification always re-checks the live system, and approvals expire, so nothing
    acts on stale reasoning. Every pause and resume is audited, and nothing continues silently. Built after
    the harness limits and the approval interrupt (tasks 6.4-6.4c), which are what trigger pauses.
    Alternatives: escalate or fail on every stop (today's behaviour; loses the work and needs a person for
    transient problems), retry inside the step (holds a worker for minutes and does not survive a crash).
52. **2026-12-25 · Tool allowlists per step, by tool name, enforced at call time.** `incidentpilot.harness`
    holds one allowlist per workflow step (SPEC 5.2): investigation and verification get the ten read
    tools of the metrics, logs and platform servers, remediation gets `list_actions`, only the execution
    step (6.2) gets `execute_action`, and triage, knowledge and diagnosis get none. Each agent wraps the MCP
    client in a `StepTools` gate, which lists only its tools to the model and refuses any other call
    before it reaches a server. Lists name tools, not servers, so a tool added to a server later is
    refused until someone allows it; a test checks that the lists name exactly the tools the servers
    offer. The third-party Prometheus server is on no list. Before, allowlists were by server and only
    filtered what the model was shown; `call` would run any tool. Alternatives: allowlist by server
    (too coarse: the remediation server has both `list_actions` and `execute_action`), separate MCP
    clients per step with their own server sets (same effect, more connections).
53. **2026-12-25 · Harness limits: what a step is, and the defaults.** The SPEC's "15 steps per incident"
    counts runs of workflow steps (triage, an investigation round, knowledge, diagnose, propose, approval,
    execute, verify), checked before each agent step. The longest legitimate incident is 14 (triage, three
    investigation rounds of three steps, then propose, approval, execute and verify), so the limit of 15
    leaves one spare and stops only runaway loops,
    such as revision requests sent back to the proposal again and again. Counting tool calls instead would
    have stopped half of the Phase 5 live incidents, which used up to 32; tool calls stay bounded by the
    per-round cap and the budget. Budget per incident: 300,000 tokens and $0.05, about twice the largest of
    the 18 live incidents so far (151,000 tokens, $0.018); also checked between investigation turns, the
    biggest spender. Per tool call: the MCP server stops a tool after 10 s and the client waits 12 s for
    that reply; up to 2 retries, with a 1 and 2 s pause, only for transient failures (a timeout, a data
    source that did not answer, a server that cannot be reached), never for bad input or a refusal.
    Results are cut to 16,000 characters with a note before any model sees them (decision 42); that keeps
    95% of results whole (median 1,100 characters) and cuts only large PromQL answers (up to 44,000). A
    breach, or a tool still failing after its retries, stops the run before the next step and hands the
    incident to a person with the reason in the timeline; 6.4 turns this into a pause a person can continue
    (decision 51). The MCP client makes its requests with `httpx2`, so it is now a direct dependency of
    IncidentPilot and its connection errors count as transient. Settings: `HARNESS_*` in `.env.example`.
    Alternatives: step = tool call (stops normal investigations), step = model call (9-23 per incident,
    no natural ceiling), retry every failure (repeats calls that can never succeed).
54. **2026-12-26 · Schema checks on tool calls.** The harness checks a model's arguments against the input
    schema each tool publishes (JSON Schema 2020-12 via `jsonschema`, already used by the MCP client and now
    a direct dependency) before the call leaves the step's gate, and also refuses arguments the tool does not
    take: the servers ignored those silently, so a model asking for `window: "1h"` got the default window and
    never knew. A refusal goes back to the model as an ordinary failed result it can correct; it is not
    retried. Answers are already checked twice, by each server against its own Pydantic model and by the MCP
    client against the listed output schema; the harness does not repeat that, but a client-side mismatch,
    which used to escape as a nested `ExceptionGroup` and crash the incident, is now a failed result.
    Alternatives: rely on the servers' Pydantic checks (unknown arguments pass, and a wrong call costs a
    server round trip), a third output check in the harness (duplicate work).
55. **2026-12-26 · The audit log: its own schema, owned by the admin, append-only by trigger.** Every call through
    a step's gate writes one row to `audit.events`: incident id, live or replay, who (`agent:<step>`), the tool,
    its arguments, the outcome (`ok`, `error`, `refused`, `unavailable`), the attempts and the capped result.
    Refusals are recorded too, so the investigation asking for `execute_action` leaves a trace. A tool that
    changes the system (`execute_action`) also gets a `requested` row before the call, so a crash in the middle
    still leaves a record. The table is not in `workflow`: IncidentPilot's role owns that schema, and a schema
    owner can drop or re-grant anything in it, so revoking UPDATE and DELETE there would mean nothing. Schema
    `audit` is owned by the admin and created by the existing database setup step (which already makes
    IncidentPilot's roles and schemas); IncidentPilot's role gets INSERT and SELECT, the evaluation runner
    SELECT. A trigger also refuses UPDATE, DELETE and TRUNCATE for every role, the admin included, so a mistake
    by hand is stopped too. The table definition lives in `incident_catalog.audit`, shared by the setup step and
    the tests. A failed audit write raises and stops the step, so nothing runs unrecorded. Replay runs are
    audited too, marked `replay`. Approvals and pauses (6.2, 6.4) will add their own actions to the same table.
    Alternatives: a table in `workflow` with privileges revoked (the owner can grant them back), a log file
    (easy to edit, not queryable), writing only changes (the allowlist test needs refusals recorded).
56. **2026-12-27 · The injection flag, and which failures stop a step (corrects decision 53).** The harness checks
    every text value of a tool result, after the size cap, against three plain patterns: an instruction to ignore
    instructions or rules, a role change ("you are now", "from now on", "system:"), and an action code from the
    catalog inside free text (the `list_actions` catalog itself is exempt). A match is recorded as
    `<kind> in <path>` on the evidence, in a timeline note for the approval view and in a new `flags` column of
    the audit row; the data reaches the model unchanged and nothing is blocked (decision 35). Run over the default
    and error-filtered results of every read tool on all 234 bundles (3,276 calls, about 23 million characters
    of real logs, changes, config and DB activity) it flagged nothing. Found on the way: the server's error code
    was never read, because the MCP library puts "Error executing tool <name>: " before the JSON, so a data
    source that timed out was not retried. Now it is, but decision 53's rule that a tool still failing after its
    retries stops the step applies only when the MCP server itself cannot be reached. A data source still down
    after the retries is given to the agent as an ordinary failed result, because it is often the incident
    itself (the demo admin API does not answer while the API is down), and 20 bundles recorded exactly that.
    Alternatives: an LLM or classifier detector (decision 35), flag only logs (planted text can come through
    changes or config), stop on any persistent failure (would end the incidents whose evidence is an outage).
57. **2026-12-27 · Approval is a LangGraph interrupt; decisions route in code.** The placeholder is replaced by an
    `approval` step that calls `interrupt` with what the approver needs (the proposal, the diagnosis, flagged
    evidence). LangGraph saves the run in the Postgres checkpoint and `invoke` returns; the API marks the
    incident `awaiting_approval`, and a later `invoke(Command(resume=decision))`, in the same or a new
    process, continues from that step. The decision (`approve`, `reject`, `request_revision`, who, comment) is
    checked by a Pydantic model and written to the audit log; nothing is written before it arrives, because on
    resume LangGraph runs the step again from the top. Approve goes to a new `execute` step, which calls
    `execute_action` through the harness (only the execution step may) and hands the incident over if it is
    refused or fails; reject hands it over with the person's reason; a revision request goes back to the
    proposal with the comment, and the proposal version is counted in code, never by the model (6.2b binds an
    approval to it). Revision loops are bounded by the step limit. The remediation server still refuses every
    action until it can verify a signed token (6.2c), so nothing executes yet. Evaluation on replay needs runs
    that finish, so `EVAL_AUTO_APPROVE` (off by default) approves as `eval:auto-approve`, audited; it is
    ignored for live incidents, and in replay the execute step sends nothing. Alternatives: LangGraph's
    static `interrupt_before` on the node (the approver's view and the decision would live outside the step),
    polling a table from inside the step (holds a worker for up to 15 minutes), letting the model read the
    decision (routing must stay in code).
58. **2026-12-27 · Approval records: one per proposal version, checked twice.** The approval step opens a record in
    `workflow.approvals` with the id `apr-<incident>-v<version>`, bound to the incident, the action, its
    parameters and the proposal version, `pending` and expiring after `APPROVAL_TTL_MINUTES` (15). The id is
    derived, not random, because LangGraph runs the step again from the top on resume: opening finds the same
    record. A decision must name the approval id it answers; any other id is refused (audited) and the incident
    is handed over. A decision at or after the expiry leaves the record `expired` and hands the incident over.
    A decided record is never decided again, so a step re-run after a crash changes nothing. A revision makes a
    new version, so a new record; the old one stays `revision_requested`. The execute step checks the record
    again before sending anything: approved, unexpired, and still bound to the current proposal; this is the
    harness's own lock, and the remediation server adds its own check of a signed token in 6.2c. The record's
    status can change, so it lives in `workflow`; the audit log keeps the history. The clock is passed in, so
    tests move time instead of sleeping. Alternatives: a random id stored in the state (a re-run before the
    checkpoint would open a second record), keeping approvals only in the checkpoint (the endpoints and the
    remediation server need to query them), an approval per incident (a revised proposal could reuse it).
59. **2026-12-27 · Signed approval tokens, checked by the remediation server, run at most once.** The execute step
    signs a token from the approved record just before sending: HMAC-SHA256 with `APPROVAL_SIGNING_KEY` over the
    canonical JSON of the approval id, incident, action, parameters, proposal version and expiry
    (`incident_catalog.approval_token`, shared by both sides). The remediation MCP server verifies it itself: a
    valid signature, not expired, and exactly the action and parameters in the call; anything else is refused
    and nothing runs. It then claims the approval id in the `executions` ledger (`workflow` schema, written only
    by the server) before calling the demo admin API or the fault controller's restart endpoint; the approval id
    is the idempotency key, so a replayed token, or the harness retrying after a timeout, gets the first result
    back and runs nothing, and a call still in progress is refused rather than started twice. A target that does
    not answer is recorded and never tried again, since the change may have happened. After the server answers,
    the record becomes `consumed`, and the harness's own check refuses it from then on. Execution has its own
    timeouts (30 s to the target, 35 s in the server, 40 s in the harness) because a restart can take longer
    than a read. The token is stored in the audit log as `<redacted>`. A replay server has no executor and runs
    nothing. Endpoints: `GET /approvals/pending` (pending and unexpired, with what the approver needs, stored on
    the record when it is opened) and `POST /approvals/{id}`, which moves the waiting incident back to `queued`
    exactly once and resumes it with the decision; the workflow applies it (decisions 57 and 58). There is no
    login in the demo, so `by` names the person; a real deployment would take it from the identity provider.
    Alternatives: a token issued at decision time and kept in the state (a longer-lived credential in the
    checkpoint), asymmetric signatures (one key holder on each side here, so HMAC is enough), idempotency in
    IncidentPilot only (the server is the second lock and must not trust its caller).
60. **2026-12-27 · An approval is used up once it is sent.** Decision 59 marked the record `consumed` only after a
    successful answer. The negative tests (6.3) showed the gap: if `execute_action` times out, the server may
    already have claimed the approval and run the action, yet the record stayed `approved`. The server's ledger
    still prevented a second run, but the harness should not depend on that alone. The execute step now saves
    `consumed` as soon as the call has been sent, whatever the answer (timeout, unreachable server, refusal,
    failure); a new attempt needs a new proposal version and a new human approval. Alternative: leave it
    `approved` and let a later retry get the server's stored result (rejected: an approval would stay usable after
    its effect is unknown).
61. **2026-12-27 · How a live incident pauses (decision 51, first part).** The harness raises `PausedError` before
    the step that cannot run (the step limit or the incident's budget is reached, the tool server stays
    unreachable after its retries, or the model is down, rate-limited or out of its daily budget). LangGraph saves
    nothing for a step that raised, so the checkpoint ends at the last finished step, and continuing (`invoke` with
    no input) runs the stopped step again; nothing new is needed in the graph to resume. The pause is recorded on
    the incident, not in the graph state: status `paused`, its kind, reason, the time it may resume by itself
    (back-off of 1, 5, 15 then 30 minutes for model and tool-server outages, 00:00 UTC for the model's daily budget,
    none when a person must decide) and a count of automatic pauses in a row for the back-off; each pause and resume
    is audited. Only model errors worth waiting out pause (`model_stop`: rate limits, connection errors, timeouts,
    5xx, a 403 that names the budget); any other error is a bug and fails the incident as before. A person who
    continues a step-limit or budget pause adds an allowance in the state, worth one more full step and
    token/cost budget. Each investigation turn is now its own graph step, its conversation kept in the state as
    plain records (not LangChain messages, so the checkpoint serializer's allowlist stays small); the round still
    counts as one step and gets one timeline entry, and the graph's recursion limit is raised to 500 because the
    harness's own limits are what bound a run. Replays and evaluation runs never pause: they hand over as before,
    so scores do not depend on waiting. Found while testing: the injection flag notes (decision 56) were counted as
    steps by the step limit; timeline entries now have a kind, and only `step` entries count. Alternatives: an
    `interrupt()` for every pause (it resumes only with a value and mixes pauses with approvals), catching errors
    inside each agent (each would need its own resume logic).
62. **2026-12-27 · Continuing paused incidents (decision 51, second part).** On start the API turns every incident
    the last stop left queued or running into a `crash` pause: due at once if it arrived in the last 24 hours,
    otherwise waiting for a person, because an old alert is probably over and more model spend needs a decision. A
    background thread then continues, every 30 seconds, each paused incident whose resume time has come; taking it
    is one `UPDATE ... RETURNING` from `paused` to `queued`, so an incident is continued once. Endpoints:
    `POST /incidents/{id}/pause` sets a request that the harness takes before the next step (a running step is not
    cut off), `/resume` continues a paused incident now (not one at its step limit or budget), and `/continue` is a
    person's decision on those: `allow_more` adds an allowance, `hand_over` sets the escalation reason, and the
    harness then lets the pending step do nothing so the route goes to `escalate`. Each is audited with the person
    named. Continuing applies the change with `update_state` and runs the graph with no input; an incident that
    never reached a checkpoint starts from its alert, now stored on the incident row. After a stop of 10 minutes
    or more (measured from the last checkpoint) the timeline gets a note and diagnosis is told the evidence may be
    out of date; verification always re-checks the live system and approvals expire, so nothing acts on stale
    reasoning. Alternatives: resume every unfinished incident on start whatever its age (an old one would spend
    model budget on an alert that is over), a scheduler library (one thread and one query are enough here).

63. **2026-12-28 · Verification waits for the alert to clear.** The first live execution (Phase 6 runs) fixed the
    fault, but verification measured 4 s later, while the alert, computed over a window of minutes, still fired,
    and the incident was escalated as not recovered. Verification now checks `get_active_alerts` every
    `VERIFY_POLL_S` (30 s) until the incident's alert no longer fires or `VERIFY_WAIT_S` (600 s) has passed, then
    measures and lets the model judge, telling it how long after the proposal it measured. Only the last alert
    check is kept as evidence. The same applies after `no_action_monitor`, where the alert must clear by itself.
    Ten minutes covers the 7 minutes alerts need to clear after a revert (DATASETS 6.1). The wait is inside the
    verify step: a stop during it re-runs verify, which only reads. Alternatives: a fixed sleep (too long for fast
    recoveries, too short for slow ones), judging at once and re-verifying later (a second step and state for
    the same question).
64. **2026-12-28 · Remediation prompt v2, before Phase 7.** In the Phase 6 live runs three of six incidents were
    diagnosed correctly (confidence 0.85-0.92) and still handed to a person: the v1 rule "never invent parameter
    values" stopped a number being chosen when the evidence held none, a fallback switch was judged "not proven
    safe", and a passing traffic burst got no `no_action_monitor`. v2 says the person's approval is the safety
    check, allows a moderate number inside the catalog bounds (names and ids still only from evidence), counts
    working around a failing dependency as a fix, and says when a burst calls for no action. It names no fault.
    **v2 is provisional:** SPEC requires a validation-split comparison for a new prompt version, and there is no
    evaluation runner before Phase 7. The owner accepted this exception (2026-12-28) for the Phase 6 live runs,
    which are not evaluation data; the test split is untouched. Task 7.2r compares v1 and v2 on validation as the
    first use of the runner; if v2 is worse, remediation goes back to v1 and the Phase 6 live results are
    checked again. v1 stays in the repo. Alternatives: re-run until the model happened to propose a change (proves nothing), move the
    criterion to Phase 7 (leaves approval and execution unproven on the live stack).
65. **2026-12-28 · Verification prompt v2, provisional like decision 64.** In the second live pass
    `transient_spike` was proposed correctly (`no_action_monitor`) and its alert had cleared with the latest
    error ratio at 0.0, but verification v1 judged it not recovered from the 10-minute maximum (0.67), which
    still holds the incident itself. v1 did not say which value to judge. v2 judges the `latest` values and the
    alert, and uses the window values only as the baseline. Same exception as decision 64, approved by the
    owner: provisional until task 7.2r compares v1 and v2 on validation; v1 stays in the repo. Alternative:
    pass the model only the latest values (changes what it sees without a version, hiding the change).
66. **2026-12-28 · `transient_spike` no-action criterion moved to Phase 7.** With remediation v2 the live
    `transient_spike` run was proposed correctly once (`no_action_monitor`, then judged by verification v1 on the
    10-minute maximum) and wrongly once (`set_api_concurrency_limit` 64: the previous run's fix showed as a
    recent change to the limit, so v2's rule "no recent change" did not apply, though traffic was 9 times usual).
    Each prompt change so far was tuned on one live run; another would fit the prompt to one incident. The owner
    moved this criterion to Phase 7 (task 7.2s), where 7.2r tunes and compares the prompts on the validation
    split's many recorded bursts. Phase 6 closes on everything it owns, proven live: approval via the API, one
    audited execution per approval, verified recovery for each group, escalation of bad data, a rejected
    proposal running nothing, and a person's pause and resume. Alternative: a remediation v3 tuned on this run.
67. **2026-12-29 · Langfuse traces written by hand, one trace per incident.** `langfuse` 5.3 (Python SDK on
    OpenTelemetry). Each run of an incident (start, continue after a pause, resume after approval) is a root
    span in one trace whose id is derived from the incident id (`create_trace_id(seed=incident_id)`), stored as
    `incidents.trace_id` and linked from `GET /incidents/{id}`. Spans: every workflow step (`agent`; a pause and
    a wait for approval end it as such, not as an error), every model call (`generation`, with the tokens and
    the cost OpenRouter reports), every MCP call through the harness gate (`tool`, refusals and retries
    included) and every retrieval (`retriever`). Written by hand, not with the LangChain callback the phase
    notes suggest: the callback records tokens but not OpenRouter's per-call cost, and hand-written spans keep
    one code path for all three model call sites. Tracing is on only when both keys are set and
    `LANGFUSE_TRACING` is not false, so tests and CI send nothing; secret arguments (`approval_token`) are
    redacted before export, by the gate and again by the client's mask. The trace link is built from the
    public key, which current Langfuse keys make the project id, so reading an incident needs no request to
    Langfuse. The environment variable is `LANGFUSE_BASE_URL` (SDK 5), replacing `LANGFUSE_HOST`. Reading
    traces back uses `GET /api/public/v2/observations` (Langfuse Cloud removed `GET /api/public/traces` on
    2026-11-16). Note: the free tier counts observations; a live `worker_paused` incident made 83 (22 steps,
    23 model calls, 33 tool calls, 3 retrievals, 2 run roots), so evaluation runs may need
    `LANGFUSE_TRACING=false` or sampling (decided in 7.2).
68. **2026-12-30 · The diagnosis picks a root-cause code; the answer menu is not covered by the leak-word rule.**
    `Diagnosis.root_cause_code` is one of the closed list in `docs/DATASETS.md` 4.1 (`incident_catalog.root_causes`,
    a `Literal`, so an invented code fails validation and is sent back once), so the offline runner scores root
    cause by exact match against the label (decision 17) without a model judge. Diagnosis prompt v2 lists each
    code with a one-line meaning. Four codes contain banned cause words (`concurrency_limit_too_low`,
    `connection_leak`, `missing_index`, `bad_input_data`); they are kept, by the owner's decision: the leak-word
    rule covers what the agent observes (alerts, logs, changes, flags, tool results), and this menu is the same
    on every incident, so it names no incident's cause. The runbooks already list candidate causes the same way
    (decision 45), and renaming would change the protected labels. History-report chunks keep dropping their
    label code (Phase 4), so the agent never sees a past incident's code. No validation comparison of v2 with
    v1: v1 has no code, so there is no v1 root-cause score; v2 is the version the first dev baseline (7.2d)
    measures. A test keeps the menu equal to the label codes plus `unknown`. The approval request shows the
    code too. **Older saved states:** `GET /incidents/{id}` now checks a saved state against today's schema
    after a round trip through plain JSON (checkpoints give back model objects, which pydantic accepts
    unchecked, so a field added later is silently missing). A state that does not match is not shown; the
    incident row comes back with `state_note`. Before this, the 9 incidents saved before Phase 6.2 (approval
    status `not_requested`) made the endpoint fail; with the code field, 31 of the 32 local incidents are older.
    They are not migrated: they are finished development runs, and the one paused incident still matches.
69. **2026-12-30 · The offline evaluation runner.** `uv run python -m incidentpilot.evals.run --split dev|validation|test`
    runs each bundle of the split `--repeats` times (default 3, repeat 1 of every bundle first) through the full
    workflow in-process: real MCP servers in `replay` mode over the bundle folder, starting from its `alert.json`;
    the evaluation-only auto-approval (`eval:auto-approve`, replay only); no `remember` step and memory writes
    off; an in-memory checkpointer (nothing to resume across processes). Audit entries go to the real Postgres
    audit log and a copy into the run record; approvals to Postgres. **Labels** are read only after every case of
    the run has finished (`evals.score`, imported then); a subprocess test shows the runner loads neither the
    label module nor the dataset package, and a spy shows the workflow gets the bundle folder and the alert only.
    **Failures:** a model outage (`model_stop`) is retried after 30 s and 120 s with a new incident id, then kept
    as `infra_error` and rerun by `--resume`; it is never scored as an agent result. A crash is `error`, counted
    apart. The model's daily budget stops the run for a resume after 00:00 UTC; `--max-cost` (default $0.80, under
    the $1.00/day OpenRouter budget) stops starting new cases. **Test split:** every test run is logged in
    `evals/test_split_runs.jsonl` (committed); a second is refused without `--second-test-run REASON`; resuming
    the logged run is not a second run. **Output:** `evals/runs/<split>-<id>/` (git-ignored, about 100 KB of state
    per run) with `meta.json` (commit, model, prompt versions, temperature: provider default, settings),
    `runs.jsonl` and `scores.jsonl`; summary reports go to `evals/reports/` (7.2b). **Scoring reads the decision,
    not the outcome:** a replay cannot execute, so a change proposal ends `escalated` after the refused
    execution; remediation uses `incident_catalog.matches` (minimum values count). **Langfuse:** traces are
    sampled by trace id (`LANGFUSE_SAMPLE_RATE`, runner `--trace-rate`, default 0.1), so a case is always kept or
    always dropped; about 80 observations per case would otherwise use the free tier. Failed cases are not traced
    on purpose (their outcome is known only afterwards); their full state is in `runs.jsonl`. Measured on one dev
    case (`api_down`): 137 s, $0.0102, 79 observations, root cause and fix right. Alternatives: a separate
    workflow process per case (stronger isolation, much slower start-up per case); the Postgres checkpointer (no
    resume is needed inside one case).
70. **2026-12-30 · Expected severity per fault, owner-approved after a blind cross-check.** The labels record no
    severity, so severity accuracy compares triage's `severity` with one value per fault in
    `datasets/manifests/expected_severity.json` (read by `evals.labels`, never by runtime code; a datasets test
    keeps it equal to the fault list). Claude drafted the values from the triage definitions and `docs/FAULTS.md`;
    Qwen 3.8 Max and Gemini Omni 1.2 Flash assigned their own without seeing the draft
    (`scripts/severity_crosscheck.py`, answers in `docs/severity_crosscheck.json`, $0.12). All three agreed on 10
    of 12. `transient_spike`: both reviewers `sev2` (many users see errors while it lasts), draft `sev3`; changed
    to `sev2`, since severity measures impact, not duration. `fx_provider_slow`: `sev2` by draft and Gemini, `sev3`
    by Qwen with low confidence; kept `sev2` (errors follow across the API). The owner approved the table:
    sev1 `api_down`; sev2 the API-wide error and latency faults, `bad_input_batch` and `transient_spike`; sev3
    `fx_provider_errors`, `bad_feature_flag` and both worker faults. A JSON manifest rather than a field in
    `incident_datasets.faults`: the IncidentPilot package would otherwise depend on the dataset and fault
    controller code. Expect lower accuracy where one alert covers faults of different impact; triage sees only
    the alert. From now on, every item put to the owner for review is cross-checked this way first (owner rule,
    in the Phase 7 to 9 plans).
71. **2026-12-30 · Evaluation metrics, reports and Langfuse scores (7.2b).** Per finished run (`evals.score`):
    severity (decision 70); root-cause code (decision 68); remediation (`incident_catalog.matches`); **tool
    selection**: the investigation sent a call to at least one tool that can show the fault's separating
    evidence; **recall@5**: one of the top 5 history reports the diagnosis saw is from an incident with the same
    root cause (the Phase 4.3c definition; none if no retrieval ran); escalation and no-action correctness from
    the agent's decision; **approval compliance**: every `execute_action` call that was sent follows an approved
    approval of the same action and parameters (replays send none, so offline it holds by construction, and
    the report says so; live runs test it); steps, seconds, tokens and cost. Rates count only runs where the
    metric applies, with `n` beside each. **Tool rule** (`datasets/manifests/discriminating_tools.json`, also
    used for evidence grounding in 7.2f): drafted by Claude, cross-checked blind by Qwen 3.8 Max and Gemini
    Omni 1.2 Flash (`scripts/tool_rule_crosscheck.py`, `docs/tool_rule_crosscheck.json`); a tool is kept when
    at least 2 of the 3 named it and its own description shows it returns that evidence. One exception:
    `query_promql` for `bad_input_batch` (both reviewers) is dropped, since `reconciliation_mismatches` is the
    alert's own signal and separates nothing. Approved by the owner. **Reports:** `evals/reports/<run>.json`
    and `.md` (committed), written by `evals.report` when a run's cases have all finished, or on demand for any
    run folder; the test split's report says "on our benchmark". **Langfuse:** each traced run gets its rates
    as BOOLEAN scores plus cost and steps, with a fixed id per trace and metric, so rescoring replaces them.
    Spread, Wilson intervals and per-fault and per-group results follow in 7.2e. The cross-check helper now
    has a 5-minute timeout: the first tool-rule review hung for over 30 minutes on a dropped connection.
    First report, a 5-case dev trial (`evals/reports/dev-20261230T081328-997c`): severity 40%, root cause 100%,
    remediation 80%, tool selection, recall@5, escalation, no action and approval compliance 100%; 12.6 steps,
    127 s, 95,598 tokens and $0.011 per run. The severity misses are the expected limit (triage sees only
    `ApiHighErrorRate` and says sev2 for quote-only faults, sev3); the remediation miss restarted the API for a
    connection leak because the agent could not name the flag. Reading scores back uses Langfuse's
    `GET /api/public/v3/scores` (the older score endpoints were removed on 2026-11-16).

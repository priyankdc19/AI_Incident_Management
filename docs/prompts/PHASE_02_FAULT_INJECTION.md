# Phase 2 — Fault injection controller (4 days)

**Goal:** break System A on purpose in 12 reversible ways with overlapping symptoms, prove every label by
experiment, add realistic noise, and keep the true cause hidden from IncidentPilot.
**ADLC/FDE concepts:** chaos engineering, ground truth, safety boundaries.
**Depends on:** Phase 1 (demo app, admin API, flags, FX stub, alerts, load script, `change_events`).

## Deliverables
- `services/fault_controller` (FastAPI, port 8002, admin API key from env).
- The 12 faults of `docs/SPEC.md` 5.4, built in two batches (first 8, then 4).
- Background noise generator and decoy changes.
- An inject–fix–recover check for every fault.
- Narrow container-restart endpoint for remediation (decision 18).
- Postgres `ground_truth` schema plus DB roles with different rights.
- `docs/FAULTS.md`: mechanism, variant parameters, symptoms, expected alert, correct and tempting wrong fix, check result.

## Design notes
- **Background reading for the owner (before 2.1, about 4–6 hours):** Google SRE book chapters "Monitoring
  Distributed Systems", "Effective Troubleshooting" and "Postmortem Culture"; the RED and USE methods; the fault
  lists of Chaos Mesh or LitmusChaos; 15–20 postmortems from `danluu/post-mortems`.
- **Endpoints:** `POST /faults/{fault_type}/inject` (body: variant parameters and seed, or random from a seed),
  `POST /faults/{run_id}/revert`, `GET /faults/active`, `POST /noise/start|stop`. All need `X-API-Key`.
  Separate router `POST /ops/restart/{service}` with its own key (`SANDBOX_OPS_API_KEY`), allowlist `api` and `worker`.
- **Run record:** run_id, fault_type, variant parameters, noise seed, previous values, started/ended timestamps,
  `expected_root_cause`, `expected_proposal`, status (`active`, `reverted`, `auto_reverted`).
- **IMPORTANT:** the `ground_truth` schema is readable only by the controller role and the evaluation runner role.
  The IncidentPilot role gets `permission denied`, enforced with Postgres grants, not application code.
- **How faults are injected** (all through narrow channels):
  - Docker: `api_down` (stop the API container). Only this container mounts the Docker socket.
  - Demo runtime config: `api_concurrency_limit_too_low`, `db_connection_leak` (flag), `bad_feature_flag`, `worker_bad_config`, `worker_paused`.
  - SQL as the controller role: `missing_index` (drop), `lock_contention` (hold a transaction on rows `POST /api/transfers`
    needs, with a neutral `application_name` such as `reporting-batch`), `bad_input_batch` (insert invalid rows).
  - FX stub control endpoint: `fx_provider_slow`, `fx_provider_errors`.
  - Load generator: `transient_spike` (a short burst that ends on its own).
- **Variants:** each fault has 2–4 parameters drawn from a seed (strength, start delay, traffic level), so the same
  fault never looks the same twice. Record them in the run.
- **Noise:** while active, the noise generator writes routine change events (deploys of unrelated services, cert
  rotation, scaling, rate-limit tweaks) every few minutes, toggles harmless flags now and then, and emits harmless warnings.
  Noise text is written once (LLM-assisted is fine), reviewed, and frozen in the repo.
- **The fault's own change event:** config faults record one about 60% of the time, worded neutrally
  (for example "config update: api settings"); the rest are out-of-band. External faults (lock, FX, bad input,
  spike) never record one. About 30% of runs get a decoy change 1–5 minutes before the fault.
- **IMPORTANT:** no log line, change event, flag name, `application_name` or alert may contain the fault name,
  "fault", "inject" or the cause. A test greps all of them.
- **Inject–fix–recover check** (per fault, as an integration test): inject and wait for the expected alert;
  apply the correct fix and confirm recovery within a deadline; inject again, apply the tempting wrong fix and
  confirm the system does not recover, or recovers only briefly. For `bad_input_batch` and `transient_spike`, confirm
  that no catalog action changes the outcome and that the spike clears on its own. A fault that fails is changed or merged.
- **Idempotency:** injecting an active fault, or reverting a finished run, returns the current run and changes nothing.
- **Auto-revert:** a timeout (default 15 minutes, configurable) reverts the fault even if nobody calls revert; on startup, stale active runs are reverted.

## Tasks
### 2.1 Prompt — Controller service and first 8 faults
> Read AGENTS.md, docs/MASTER_PROMPT.md, STATUS.md and this file. In `services/fault_controller` build the
> FastAPI service with the endpoints above, the run record in the `ground_truth` schema (IncidentPilot role
> denied by grants), variants from a seed, idempotency and auto-revert. Implement `api_down`,
> `api_concurrency_limit_too_low` (replaced `db_pool_too_small`, decision 29), `db_connection_leak`, `missing_index`, `fx_provider_slow`, `bad_feature_flag`,
> `worker_bad_config`, `worker_paused`. Add the `/ops/restart` router with its own key and allowlist.

### 2.2 Prompt — Noise and the remaining 4 faults
> Add the noise generator, the uncertain own-change event and decoys as described. Implement `lock_contention`,
> `fx_provider_errors`, `bad_input_batch`, `transient_spike`. Add the leak-word test over logs, change events,
> flag names and alert definitions.

### 2.3 Prompt — Inject–fix–recover checks and FAULTS.md
> For every fault, add the inject–fix–recover integration test. Run all of them and record results in
> `docs/FAULTS.md` together with mechanism, variants, symptoms, expected alert, correct and tempting wrong fix.
> Change or merge any fault that fails.

## Tests
- Missing or wrong API key returns 401 on every endpoint; the ops key cannot call fault endpoints and the reverse.
- `/ops/restart` refuses any service outside the allowlist.
- For each fault: inject, expected alert, revert, healthy again.
- For each fault: inject–fix–recover check passes.
- Double inject and double revert change nothing; auto-revert fires after a short test timeout.
- The IncidentPilot DB role is denied on `ground_truth` (negative test).
- Leak-word test passes.

## Risks
- **Alert latency:** alerts need 1–3 minutes; tests poll with a deadline instead of fixed sleeps. The full check suite is slow; mark it as integration and run it on demand.
- **Faults that cannot be told apart:** the check reveals them; that is its purpose.
- **Docker socket access on Windows:** check the controller can stop and start containers before building on it.
- **Stuck faults:** `GET /faults/active` plus auto-revert on startup covers a crashed controller.
- **Flaky recovery on Docker Desktop:** use "wait until healthy" checks with deadlines, and retry a run once before calling it a failure.

## Success criteria (all must be true to close the phase)
- All 12 faults produce their expected alert and pass the inject–fix–recover check (or were changed until they do).
- Noise and decoys run; the leak-word test passes.
- Revert returns the app to healthy; ground truth is unreadable by IncidentPilot's DB user; tests pass.

## Checklist
- [x] Read AGENTS.md, MASTER_PROMPT.md, STATUS.md; confirm Phase 1 is closed
- [ ] Owner background reading done (SRE chapters, RED/USE, chaos catalogs, postmortems)
- [x] 2.1 Controller API (inject / revert / active) protected by API key; variants from a seed
- [x] 2.1b Runs stored in `ground_truth` schema; IncidentPilot DB role denied
- [x] 2.1c First 8 faults implemented
- [x] 2.1d `/ops/restart` with own key (`SANDBOX_OPS_API_KEY` in `.env.example`) and allowlist
- [x] 2.1e Idempotent revert; auto-revert timeout and startup cleanup
- [ ] 2.2 Noise generator, uncertain own-change event, decoys
- [ ] 2.2b Remaining 4 faults implemented
- [ ] 2.2c Leak-word test passes
- [ ] 2.3 Inject–fix–recover check passes for all 12 faults
- [ ] 2.3b `docs/FAULTS.md` written with check results
- [ ] `.\tasks.ps1 check` passes; STATUS.md updated; one-line log entry added

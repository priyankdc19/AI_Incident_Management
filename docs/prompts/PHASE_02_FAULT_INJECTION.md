# Phase 2 — Fault injection controller (2 days)

**Goal:** break System A on purpose, reversibly, and keep the true cause hidden from IncidentPilot.
**ADLC/FDE concepts:** chaos engineering, ground truth, safety boundaries.
**Depends on:** Phase 1 (demo app, alerts, load script, `worker_config`, `change_events`).

## Deliverables
- `services/fault_controller` (FastAPI, port 8002, admin API key from env).
- Three faults: `api_down`, `db_pool_exhaustion`, `batch_failure`.
- Postgres `ground_truth` schema plus two DB roles with different rights.
- `docs/FAULTS.md`: symptoms, expected alert and correct fix for each fault.

## Design notes
- **Endpoints:** `POST /faults/{fault_type}/inject`, `POST /faults/{run_id}/revert`, `GET /faults/active`. All need the `X-API-Key` header.
- **Run record:** run_id, fault_type, parameters, previous values, started/ended timestamps,
  `expected_root_cause`, `expected_remediation`, status (`active`, `reverted`, `auto_reverted`).
- **IMPORTANT:** the `ground_truth` schema is readable only by the controller role and the evaluation runner role.
  The IncidentPilot role gets `permission denied`, enforced with Postgres grants, not application code.
- **How each fault works:**
  - `api_down`: stop the demo API container through the Docker API. Revert starts it again.
  - `db_pool_exhaustion`: set a tiny `DB_POOL_SIZE`, restart the API, run the load script. Revert restores the saved value.
  - `batch_failure`: write an invalid value to `worker_config`. Revert restores the previous row.
- **Realism:** each fault also writes a normal-looking row to `change_events`, so the investigation agent can find it as a "recent change" and not as a label. The row must not contain the words "fault" or "injected".
- **Idempotency:** injecting an already active fault, or reverting a finished run, returns the current run and changes nothing.
- **Auto-revert:** a timeout (default 15 minutes, configurable) reverts the fault even if nobody calls revert.
- **Docker socket:** only the controller container mounts it. Note this in ARCHITECTURE.md.

## Tasks
### 2.1 Prompt — Controller service
> Read AGENTS.md, docs/MASTER_PROMPT.md, STATUS.md and this file. In `services/fault_controller` build a
> FastAPI service (admin only, API key from env) with `POST /faults/{fault_type}/inject`,
> `POST /faults/{run_id}/revert`, `GET /faults/active`. Support three fault types:
> `api_down` (stop the API container via the Docker API), `db_pool_exhaustion` (set a tiny pool size and
> run the load script), `batch_failure` (write an invalid worker config). Every injection records a run:
> run_id, fault_type, parameters, previous values, timestamps, `expected_root_cause`, `expected_remediation`.
> Store runs in a `ground_truth` schema that the IncidentPilot DB user **cannot** read (enforce with Postgres grants).

### 2.2 Prompt — Safety and tests
> Every fault must be revertible and idempotent (double inject / double revert is safe). Add an
> auto-revert timeout. Write tests for inject → symptom observed → revert → healthy, and a test proving the
> IncidentPilot DB role gets "permission denied" on ground truth. Document each fault in `docs/FAULTS.md`
> (symptoms, expected alert, correct fix).

## Tests
- Missing or wrong API key returns 401 on every endpoint.
- For each fault: inject, symptom visible (metric or alert), revert, healthy again.
- Double inject and double revert change nothing.
- Auto-revert fires after a short test timeout.
- The IncidentPilot DB role is denied on `ground_truth` (negative test).

## Risks
- **Alert latency:** alerts need about a minute; tests poll with a deadline instead of fixed sleeps.
- **Docker socket access on Windows:** check the controller can stop and start containers before building on it.
- **Leaking the cause:** log lines and `change_events` text must not reveal the fault name. Review them by hand once.
- **Stuck faults:** if the controller crashes, a fault could stay active. `GET /faults/active` plus auto-revert on startup covers this.

## Success criteria (all must be true to close the phase)
- Each of the 3 faults produces its alert in Alertmanager within ~1 minute.
- Revert returns the app to healthy; tests pass; ground truth is unreadable by IncidentPilot's DB user.

## Checklist
- [ ] Read AGENTS.md, MASTER_PROMPT.md, STATUS.md; confirm Phase 1 is closed
- [ ] 2.1 Controller API (inject / revert / active) protected by API key
- [ ] 2.1b `api_down` fault
- [ ] 2.1c `db_pool_exhaustion` fault
- [ ] 2.1d `batch_failure` fault
- [ ] 2.1e Runs stored in `ground_truth` schema; IncidentPilot DB role denied
- [ ] 2.1f Each fault writes a neutral `change_events` row
- [ ] 2.2 Revert is idempotent; auto-revert timeout works
- [ ] 2.2b Tests: inject → symptom → revert → healthy, for each fault
- [ ] 2.2c `docs/FAULTS.md` written
- [ ] Each fault's alert reaches Alertmanager within ~1 minute (verified)
- [ ] `.\tasks.ps1 check` passes; STATUS.md updated; one-line log entry added

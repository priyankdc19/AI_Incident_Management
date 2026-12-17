# Phase 2 — Fault injection controller (2 days)

**Goal:** break System A on purpose, reversibly, and keep the true cause hidden from IncidentPilot.
**ADLC/FDE concepts:** chaos engineering, ground truth, safety boundaries.

## 2.1 Prompt — Controller service
> Read AGENTS.md, docs/MASTER_PROMPT.md, STATUS.md and this file. In `services/fault_controller` build a
> FastAPI service (admin only, API key from env) with `POST /faults/{fault_type}/inject`,
> `POST /faults/{run_id}/revert`, `GET /faults/active`. Support three fault types:
> `api_down` (stop the API container via the Docker API), `db_pool_exhaustion` (set a tiny pool size and
> run the load script), `batch_failure` (write an invalid worker config). Every injection records a run:
> run_id, fault_type, parameters, previous values, timestamps, `expected_root_cause`, `expected_remediation`.
> Store runs in a `ground_truth` schema that the IncidentPilot DB user **cannot** read (enforce with Postgres grants).

## 2.2 Prompt — Safety and tests
> Every fault must be revertible and idempotent (double inject / double revert is safe). Add an
> auto-revert timeout. Write tests for inject → symptom observed → revert → healthy, and a test proving the
> IncidentPilot DB role gets "permission denied" on ground truth. Document each fault in `docs/FAULTS.md`
> (symptoms, expected alert, correct fix).

## Success criteria (all must be true to close the phase)
- Each of the 3 faults produces its alert in Alertmanager within ~1 minute.
- Revert returns the app to healthy; tests pass; ground truth is unreadable by IncidentPilot's DB user.

## Checklist
- [ ] 2.1 Controller API (inject / revert / active) protected by API key
- [ ] 2.1b `api_down` fault
- [ ] 2.1c `db_pool_exhaustion` fault
- [ ] 2.1d `batch_failure` fault
- [ ] 2.1e Runs stored in `ground_truth` schema; IncidentPilot DB role denied
- [ ] 2.2 Revert is idempotent; auto-revert timeout works
- [ ] 2.2b Tests: inject → symptom → revert → healthy, for each fault
- [ ] 2.2c `docs/FAULTS.md` written
- [ ] `.\tasks.ps1 check` passes; STATUS.md updated

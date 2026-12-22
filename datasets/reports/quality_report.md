# Dataset quality report: full

234 accepted bundles. Recorder commits: 45a17c4f7a10, 55e226387d5e, b7f03ab992bd.

## 1. Bundles per fault and split

| Fault | dev | history | test | validation | total |
|---|---|---|---|---|---|
| `api_concurrency_limit_too_low` | 5 | 7 | 4 | 4 | 20 |
| `api_down` | 5 | 7 | 4 | 4 | 20 |
| `bad_feature_flag` | 5 | 7 | 4 | 4 | 20 |
| `bad_input_batch` | 5 | 7 | 4 | 4 | 20 |
| `db_connection_leak` | 5 | 7 | 4 | 4 | 20 |
| `fx_provider_errors` | 5 | 7 | 4 | 4 | 20 |
| `fx_provider_slow` | 5 | 7 | 4 | 4 | 20 |
| `lock_contention` | 0 | 0 | 14 | 0 | 14 |
| `missing_index` | 5 | 7 | 4 | 4 | 20 |
| `transient_spike` | 5 | 7 | 4 | 4 | 20 |
| `worker_bad_config` | 5 | 7 | 4 | 4 | 20 |
| `worker_paused` | 5 | 7 | 4 | 4 | 20 |

## 2. Discards

234 attempts, 0 discarded (0%, within the 15% limit).

| Fault | Attempts | Discarded | Reasons |
|---|---|---|---|
| `api_concurrency_limit_too_low` | 20 | 0 | - |
| `api_down` | 20 | 0 | - |
| `bad_feature_flag` | 20 | 0 | - |
| `bad_input_batch` | 20 | 0 | - |
| `db_connection_leak` | 20 | 0 | - |
| `fx_provider_errors` | 20 | 0 | - |
| `fx_provider_slow` | 20 | 0 | - |
| `lock_contention` | 14 | 0 | - |
| `missing_index` | 20 | 0 | - |
| `transient_spike` | 20 | 0 | - |
| `worker_bad_config` | 20 | 0 | - |
| `worker_paused` | 20 | 0 | - |

## 3. Validators

- **schemas:** pass
- **splits:** pass
- **held-out fault:** pass
- **catalog:** pass
- **leakage:** pass
- **history reports:** pass

## 4. Noise

- Change events per bundle (2-hour window): mean 40.9, min 9, max 49.
- Decoy change before the incident: 72 of 234 (31%, target 30%).
- Own change event, for faults that have one: 68 of 120 (57%, target 60%).

## 5. Baselines on dev (55 cases)

Root-cause accuracy, fitted on the 77 history cases, with 95% Wilson intervals.

| Baseline | all | easy | errors | latency | no_action |
|---|---|---|---|---|---|
| majority class | 9% (4%-20%, n=55) | 0% (0%-20%, n=15) | 0% (0%-20%, n=15) | 0% (0%-20%, n=15) | 50% (24%-76%, n=10) |
| alert-name lookup | 45% (33%-58%, n=55) | 100% (80%-100%, n=15) | 33% (15%-58%, n=15) | 0% (0%-20%, n=15) | 50% (24%-76%, n=10) |
| blame latest change | 11% (5%-22%, n=55) | 0% (0%-20%, n=15) | 7% (1%-30%, n=15) | 27% (11%-52%, n=15) | 10% (2%-40%, n=10) |

**Benchmark validity check:** alert-name lookup and blame latest change at most 40% on latency and errors; passes.


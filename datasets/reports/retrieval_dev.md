# Retrieval on the dev split (Phase 4.3c)

55 dev incidents; the knowledge base holds 6 runbooks (42 step chunks) and 77 history-split reports (7 per root cause). Queries come only from agent-visible evidence (the alert and our MCP tools over the replay bundle); labels are used only to score. Prompts `knowledge` {'rewrite': 'v2', 'check': 'v1', 'answer': 'v1'}, embeddings `qwen3-embedding:0.6b`, model `openai/gpt-6-luna`.

A report is relevant when its incident had the same root cause. recall@5 = share of incidents with at least one relevant report in the top 5 (95% Wilson interval); precision@5 = share of the top 5 that is relevant; MRR@5 = mean 1/rank of the first relevant report.

| Mode | recall@5 | 95% interval | precision@5 | MRR@5 | model calls | cost | s per incident |
|---|---|---|---|---|---|---|---|
| plain | 56% (31/55) | 43%-69% | 49% | 0.53 | 0 | $0.0000 | 6.2 |
| filtered | 56% (31/55) | 43%-69% | 49% | 0.53 | 0 | $0.0000 | 6.3 |
| rewritten | 67% (37/55) | 54%-78% | 49% | 0.54 | 55 | $0.0178 | 12.6 |
| agentic | 78% (43/55) | 66%-87% | 59% | 0.68 | 165 | $0.0698 | 24.5 |

These dev results were used to tune retrieval (decision 44: v1 merged queries by raw score and scored 69% agentic, 76% rewritten; v2 fuses ranks and asks for diverse queries). Model replies vary between runs, so differences inside the intervals are noise. The validation split is the unbiased check (Phase 7).

Modes: `plain` = the evidence as one query, no filter, no model; `filtered` = plus the alert's service as a metadata filter (dropped when fewer than 5 reports match); `rewritten` = plus up to 3 model-written queries; `agentic` = plus the "is this enough?" check, a second search when it says no, and a cited answer.

## recall@5 by root cause

| Root cause | n | plain | filtered | rewritten | agentic |
|---|---|---|---|---|---|
| bad_input_data | 5 | 5/5 | 5/5 | 4/5 | 4/5 |
| concurrency_limit_too_low | 5 | 5/5 | 5/5 | 5/5 | 5/5 |
| connection_leak | 5 | 0/5 | 0/5 | 2/5 | 2/5 |
| dependency_errors | 5 | 1/5 | 1/5 | 4/5 | 5/5 |
| dependency_slow | 5 | 0/5 | 0/5 | 1/5 | 2/5 |
| faulty_feature_flag | 5 | 0/5 | 0/5 | 1/5 | 4/5 |
| missing_index | 5 | 0/5 | 0/5 | 0/5 | 1/5 |
| service_down | 5 | 5/5 | 5/5 | 5/5 | 5/5 |
| transient_load | 5 | 5/5 | 5/5 | 5/5 | 5/5 |
| worker_config_invalid | 5 | 5/5 | 5/5 | 5/5 | 5/5 |
| worker_stopped | 5 | 5/5 | 5/5 | 5/5 | 5/5 |

## Agentic mode

- Second search: 40 of 55 incidents.
- Citations per answer: mean 6.0, answers without any: 0; labels that matched no snippet (removed): 0.
- Runbook steps always from the alert's own runbook: True.
- Tokens: 281702 prompt (11% served from the provider cache), 77443 completion; cost $0.0698 for 55 incidents.

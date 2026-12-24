"""Retrieval evaluation on the dev split (Phase 4.3c).

For each dev bundle the query is built only from agent-visible evidence (`evals.evidence`); the
label is read afterwards, here, to score. A retrieved history report is relevant when its incident
had the same root cause as the dev incident.

- recall@5: share of dev incidents with at least one relevant report in the top 5 (hit rate).
- precision@5: share of the top 5 that are relevant (each root cause has 7 history reports).
- MRR@5: mean of 1 / rank of the first relevant report (0 if none in the top 5).

    uv run python -m incidentpilot.evals.retrieval            # run (about 45 min, about $0.09)
    uv run python -m incidentpilot.evals.retrieval report     # rewrite the report from details
"""

import json
import math
import time
from collections import Counter, defaultdict
from typing import Any

from incidentpilot.evals.evidence import context
from incidentpilot.knowledge.retrieve import PROMPT_VERSIONS, IncidentContext, Mode, Retriever
from incidentpilot.knowledge.settings import ROOT, KnowledgeSettings
from incidentpilot.knowledge.store import QdrantStore
from incidentpilot.llm import LLMClient, LLMSettings

BUNDLES = ROOT / "datasets" / "output" / "bundles"
LABELS = ROOT / "datasets" / "output" / "labels" / "labels.jsonl"
CONTEXTS = ROOT / "datasets" / "output" / "retrieval" / "dev_contexts.json"
REPORT = ROOT / "datasets" / "reports" / "retrieval_dev.md"
DETAILS = ROOT / "datasets" / "reports" / "retrieval_dev.json"
MODES: tuple[Mode, ...] = ("plain", "filtered", "rewritten", "agentic")
K = 5


def wilson(successes: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return 0.0, 0.0
    p = successes / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return centre - half, centre + half


def dev_contexts(dev: list[str]) -> dict[str, IncidentContext]:
    """Built once and kept, so every mode searches with exactly the same evidence."""
    cached: dict[str, Any] = (
        json.loads(CONTEXTS.read_text(encoding="utf-8")) if CONTEXTS.exists() else {}
    )
    for bundle_id in dev:
        if bundle_id not in cached:
            cached[bundle_id] = context(BUNDLES / bundle_id).model_dump()
    CONTEXTS.parent.mkdir(parents=True, exist_ok=True)
    CONTEXTS.write_text(json.dumps(cached, indent=1), encoding="utf-8")
    return {b: IncidentContext.model_validate(cached[b]) for b in dev}


def score(ranked: list[str], relevant: set[str]) -> tuple[bool, float, float]:
    top = ranked[:K]
    hits = [doc in relevant for doc in top]
    first = next((rank for rank, hit in enumerate(hits, start=1) if hit), None)
    return any(hits), sum(hits) / K, 1 / first if first else 0.0


def main() -> None:
    settings = KnowledgeSettings()
    splits: dict[str, str] = json.loads(settings.splits_file.read_text(encoding="utf-8"))
    labels = [json.loads(line) for line in LABELS.read_text(encoding="utf-8").splitlines()]
    cause = {row["bundle_id"]: row["root_cause_code"] for row in labels}
    dev = sorted(b for b, split in splits.items() if split == "dev")
    report_cause = {
        f"history-{item['bundle_id']}": item["root_cause_code"]
        for item in (
            json.loads(p.read_text(encoding="utf-8"))
            for p in settings.history_reports_dir.glob("*.json")
        )
    }
    contexts = dev_contexts(dev)
    llm = LLMClient(LLMSettings())
    store = QdrantStore(settings.qdrant_url, settings.qdrant_collection)
    retriever = Retriever(store, llm)
    rows: list[dict[str, Any]] = []
    try:
        for mode in MODES:
            for bundle_id in dev:
                started = time.monotonic()
                knowledge = retriever.retrieve(contexts[bundle_id], mode)
                ranked = [h.doc_id for h in knowledge.history]
                relevant = {d for d, c in report_cause.items() if c == cause[bundle_id]}
                hit, precision, rr = score(ranked, relevant)
                rows.append(
                    {
                        "mode": mode,
                        "bundle_id": bundle_id,
                        "root_cause_code": cause[bundle_id],
                        "alert": contexts[bundle_id].alert,
                        "hit": hit,
                        "precision": precision,
                        "rr": rr,
                        "ranked": ranked,
                        "runbook": [h.citation for h in knowledge.runbook],
                        "runbook_alert_ok": all(
                            h.alert == contexts[bundle_id].alert for h in knowledge.runbook
                        ),
                        "rounds": knowledge.rounds,
                        "enough": knowledge.enough,
                        "queries": knowledge.queries,
                        "answer": knowledge.answer,
                        "citations": knowledge.citations,
                        "dropped_citations": knowledge.dropped_citations,
                        "usage": knowledge.usage.model_dump(),
                        "seconds": round(time.monotonic() - started, 2),
                    }
                )
            print(f"{mode}: done")
    finally:
        llm.close()
        store.close()
    DETAILS.write_text(json.dumps(rows, indent=1), encoding="utf-8")
    REPORT.write_text(render(rows, len(dev)), encoding="utf-8")
    print(f"wrote {REPORT.relative_to(ROOT)}")


def rerender() -> None:
    """Rewrite the report from the stored details, without running anything."""
    rows = json.loads(DETAILS.read_text(encoding="utf-8"))
    REPORT.write_text(render(rows, len({r["bundle_id"] for r in rows})), encoding="utf-8")


def _pct(value: float) -> str:
    return f"{100 * value:.0f}%"


def render(rows: list[dict[str, Any]], n: int) -> str:
    by_mode: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_mode[row["mode"]].append(row)
    out = [
        "# Retrieval on the dev split (Phase 4.3c)",
        "",
        f"{n} dev incidents; the knowledge base holds 6 runbooks (42 step chunks) and 77 "
        "history-split reports (7 per root cause). Queries come only from agent-visible evidence "
        "(the alert and our MCP tools over the replay bundle); labels are used only to score. "
        f"Prompts `knowledge` {PROMPT_VERSIONS}, embeddings `qwen3-embedding:0.6b`, "
        "model `openai/gpt-6-luna`.",
        "",
        "A report is relevant when its incident had the same root cause. recall@5 = share of "
        "incidents with at least one relevant report in the top 5 (95% Wilson interval); "
        "precision@5 = share of the top 5 that is relevant; MRR@5 = mean 1/rank of the first "
        "relevant report.",
        "",
        "| Mode | recall@5 | 95% interval | precision@5 | MRR@5 | model calls | cost "
        "| s per incident |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for mode, items in by_mode.items():
        hits = sum(r["hit"] for r in items)
        low, high = wilson(hits, len(items))
        calls = sum(r["usage"]["calls"] for r in items)
        cost = sum(r["usage"]["cost_usd"] for r in items)
        seconds = sum(r["seconds"] for r in items) / len(items)
        out.append(
            f"| {mode} | {_pct(hits / len(items))} ({hits}/{len(items)}) | {_pct(low)}-"
            f"{_pct(high)} | {_pct(sum(r['precision'] for r in items) / len(items))} | "
            f"{sum(r['rr'] for r in items) / len(items):.2f} | {calls} | ${cost:.4f} | "
            f"{seconds:.1f} |"
        )
    out += [
        "",
        "These dev results were used to tune retrieval (decision 44: v1 merged queries by raw "
        "score and scored 69% agentic, 76% rewritten; v2 fuses ranks and asks for diverse "
        "queries). Model replies vary between runs, so differences inside the intervals are "
        "noise. The validation split is the unbiased check (Phase 7).",
        "",
        "Modes: `plain` = the evidence as one query, no filter, no model; `filtered` = plus the "
        "alert's service as a metadata filter (dropped when fewer than 5 reports match); "
        "`rewritten` = plus up to 3 model-written queries; `agentic` = plus the "
        '"is this enough?" check, a second search when it says no, and a cited answer.',
        "",
        "## recall@5 by root cause",
        "",
        "| Root cause | n | " + " | ".join(by_mode) + " |",
        "|---|---|" + "---|" * len(by_mode),
    ]
    causes = sorted({r["root_cause_code"] for r in rows})
    for code in causes:
        cells = []
        for items in by_mode.values():
            mine = [r for r in items if r["root_cause_code"] == code]
            cells.append(f"{sum(r['hit'] for r in mine)}/{len(mine)}")
        count = len([r for r in next(iter(by_mode.values())) if r["root_cause_code"] == code])
        out.append(f"| {code} | {count} | " + " | ".join(cells) + " |")
    agentic = by_mode.get("agentic", [])
    if agentic:
        rounds = Counter(r["rounds"] for r in agentic)
        cited = [len(r["citations"]) for r in agentic]
        dropped = sum(len(r["dropped_citations"]) for r in agentic)
        usage = [r["usage"] for r in agentic]
        prompt = sum(u["prompt_tokens"] for u in usage)
        cached = sum(u["cached_tokens"] for u in usage)
        out += [
            "",
            "## Agentic mode",
            "",
            f"- Second search: {rounds.get(2, 0)} of {len(agentic)} incidents.",
            f"- Citations per answer: mean {sum(cited) / len(cited):.1f}, answers without any: "
            f"{sum(1 for c in cited if c == 0)}; labels that matched no snippet (removed): "
            f"{dropped}.",
            f"- Runbook steps always from the alert's own runbook: "
            f"{all(r['runbook_alert_ok'] for r in agentic)}.",
            f"- Tokens: {prompt} prompt ({_pct(cached / prompt) if prompt else '0%'} served from "
            f"the provider cache), {sum(u['completion_tokens'] for u in usage)} completion; cost "
            f"${sum(u['cost_usd'] for u in usage):.4f} for {len(agentic)} incidents.",
        ]
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    import sys

    rerender() if sys.argv[1:] == ["report"] else main()

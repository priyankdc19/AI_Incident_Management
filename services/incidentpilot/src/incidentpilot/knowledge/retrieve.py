"""Agentic RAG over Qdrant: rewrite the query, filter, search, check "is this enough?", search once
more if not, and answer with citations (Phase 4.3, decision 44).

Retrieval returns short snippets with ids, never whole documents (context engineering). Every model
call keeps its instructions as a fixed system prompt, so the provider can cache it (decision 43).
"""

import json
import re
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ValidationError

from incidentpilot import tracing
from incidentpilot.knowledge.store import Filters, QdrantStore
from incidentpilot.llm import ChatResult, LLMClient
from incidentpilot.untrusted import escape

PROMPTS = Path(__file__).parents[3] / "prompts" / "knowledge"
PROMPT_VERSIONS = {"rewrite": "v2", "check": "v1", "answer": "v1"}
RRF_K = 60  # reciprocal rank fusion constant (the usual value)
QUERY_INSTRUCTION = (
    "Instruct: Given a description of a production incident, retrieve runbook steps and past "
    "incident reports that explain it\nQuery: "
)
SNIPPET_CHARS = 700
HISTORY_K = 5
RUNBOOK_K = 2
CANDIDATES = 10
# Past incidents: history-split reports and verified resolutions of live incidents (SPEC 5.6).
PAST: list[str] = ["history_report", "verified_resolution"]
LABEL = re.compile(r"\[K(\d+)\]")


def prompt(name: str) -> str:
    return (PROMPTS / f"{name}-{PROMPT_VERSIONS[name]}.md").read_text(encoding="utf-8").strip()


class IncidentContext(BaseModel):
    """What the investigation knows: the alert as received and evidence lines from the tools."""

    alert: str
    service: str
    summary: str
    evidence: list[str]


class Hit(BaseModel):
    citation: str
    doc_id: str
    source_type: str
    alert: str
    title: str
    score: float
    snippet: str


class Rewrite(BaseModel):
    queries: list[str]


class Check(BaseModel):
    enough: bool
    missing: str = ""
    next_query: str = ""


class Answer(BaseModel):
    answer: str


class Usage(BaseModel):
    calls: int = 0
    prompt_tokens: int = 0
    cached_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0

    def add(self, result: ChatResult) -> None:
        self.calls += 1
        self.prompt_tokens += result.prompt_tokens
        self.cached_tokens += result.cached_tokens
        self.completion_tokens += result.completion_tokens
        self.cost_usd += result.cost_usd


class Knowledge(BaseModel):
    queries: list[str]
    filters: dict[str, str]
    rounds: int
    enough: bool
    history: list[Hit]
    runbook: list[Hit]
    answer: str
    citations: list[str]
    dropped_citations: list[str]
    usage: Usage


Mode = Literal["plain", "filtered", "rewritten", "agentic"]


def _fence(context: IncidentContext) -> str:
    evidence = escape("\n".join(f"- {line}" for line in context.evidence))
    return (
        f"Alert: {context.alert} on {context.service}. {context.summary}\n"
        f"<evidence>\n{evidence}\n</evidence>"
    )


def _snippets(hits: list[Hit]) -> str:
    rows = [f"[K{n}] ({h.source_type}) {escape(h.snippet)}" for n, h in enumerate(hits, start=1)]
    return "<snippets>\n" + "\n\n".join(rows) + "\n</snippets>"


def fuse(lists: list[list[Hit]]) -> list[Hit]:
    """Reciprocal rank fusion: a document scores sum(1 / (RRF_K + rank)) over the lists, so no
    single query's raw similarity can push out what the others agree on."""
    fused: dict[str, float] = {}
    best: dict[str, Hit] = {}
    for hits in lists:
        for rank, hit in enumerate(hits, start=1):
            fused[hit.doc_id] = fused.get(hit.doc_id, 0.0) + 1 / (RRF_K + rank)
            if hit.doc_id not in best or hit.score > best[hit.doc_id].score:
                best[hit.doc_id] = hit
    return sorted(best.values(), key=lambda h: (-fused[h.doc_id], -h.score))


class Retriever:
    def __init__(self, store: QdrantStore, llm: LLMClient) -> None:
        self._store = store
        self._llm = llm

    def search(self, query: str, filters: Filters, limit: int) -> list[Hit]:
        vector = self._llm.embed(QUERY_INSTRUCTION + query).vector
        found = self._store.search(vector, filters, limit)
        return [
            Hit(
                citation=p.payload["chunk_id"],
                doc_id=p.payload["doc_id"],
                source_type=p.payload["source_type"],
                alert=p.payload["alert"],
                title=p.payload["title"],
                score=round(p.score, 4),
                snippet=p.payload["text"][:SNIPPET_CHARS],
            )
            for p in found
        ]

    def _ranked(self, queries: list[str], filters: dict[str, str]) -> list[list[Hit]]:
        """One ranked list per query; with too few documents, drop the filters once."""
        scope: Filters = {"source_type": PAST, **filters}
        lists = [self.search(query, scope, CANDIDATES) for query in queries]
        if filters and len({h.doc_id for hits in lists for h in hits}) < HISTORY_K:
            return self._ranked(queries, {})
        return lists

    def _ask(self, name: str, user: str, model: type[BaseModel], usage: Usage) -> Any:
        result = self._llm.chat(user, system=prompt(name), json_object=True)
        usage.add(result)
        try:
            return model.model_validate(json.loads(result.text))
        except (ValidationError, json.JSONDecodeError):
            return None

    def retrieve(self, context: IncidentContext, mode: Mode = "agentic") -> Knowledge:
        """`plain`: the context as one query, no filter, no model. `filtered`: plus the service
        filter. `rewritten`: plus model-written queries. `agentic`: plus the sufficiency check, a
        second search when needed, and a cited answer. The modes exist for the recall comparison."""
        asked = {"alert": context.alert, "service": context.service, "mode": mode}
        with tracing.span("retrieve", "retriever", input=asked) as span:
            knowledge = self._retrieve(context, mode)
            hits = [{"citation": h.citation, "score": h.score} for h in knowledge.history]
            hits += [{"citation": h.citation, "score": h.score} for h in knowledge.runbook]
            span.update(
                output={"queries": knowledge.queries, "hits": hits, "cited": knowledge.citations},
                metadata={"rounds": knowledge.rounds, "enough": knowledge.enough},
            )
            return knowledge

    def _retrieve(self, context: IncidentContext, mode: Mode) -> Knowledge:
        usage = Usage()
        fenced = _fence(context)
        queries = [f"{context.alert} {context.summary} " + " ".join(context.evidence)]
        if mode in ("rewritten", "agentic"):
            rewrite = self._ask("rewrite", fenced, Rewrite, usage)
            if rewrite and rewrite.queries:
                # the evidence itself stays one of the searches; rewrites add other angles
                queries += [q for q in rewrite.queries[:3] if q.strip()]
        filters = {} if mode == "plain" else {"service": context.service}
        lists = self._ranked(queries, filters)
        history = fuse(lists)
        runbook = self.search(
            queries[0], {"source_type": "runbook", "alert": context.alert}, RUNBOOK_K
        )
        rounds, enough = 1, True
        if mode == "agentic":
            shown = history[:HISTORY_K] + runbook
            check = self._ask("check", f"{fenced}\n{_snippets(shown)}", Check, usage)
            enough = check is None or check.enough
            if not enough and check.next_query.strip():
                rounds = 2
                queries.append(check.next_query.strip())
                lists += self._ranked([check.next_query.strip()], {})
                history = fuse(lists)
        history = history[:HISTORY_K]
        answer, cited, dropped = "", [], []
        if mode == "agentic":
            shown = history + runbook
            reply = self._ask("answer", f"{fenced}\n{_snippets(shown)}", Answer, usage)
            answer = reply.answer if reply else ""
            labels = [int(n) for n in LABEL.findall(answer)]
            cited = sorted({shown[n - 1].citation for n in labels if 1 <= n <= len(shown)})
            dropped = sorted({f"K{n}" for n in labels if not 1 <= n <= len(shown)})
            answer = LABEL.sub(
                lambda m: (
                    f"[{shown[int(m.group(1)) - 1].citation}]"
                    if 1 <= int(m.group(1)) <= len(shown)
                    else ""
                ),
                answer,
            )
        return Knowledge(
            queries=queries,
            filters=filters,
            rounds=rounds,
            enough=enough,
            history=history,
            runbook=runbook,
            answer=answer,
            citations=cited,
            dropped_citations=dropped,
            usage=usage,
        )

"""Rebuild the knowledge collection: runbook steps, history-split reports and the verified
resolutions stored in Postgres (so a rebuild never loses long-term memory).

uv run python -m incidentpilot.knowledge.index
"""

import json
import logging
import time

from incidentpilot import memory
from incidentpilot.knowledge.documents import Chunk, history_chunks, runbook_chunks
from incidentpilot.knowledge.runbooks import load
from incidentpilot.knowledge.settings import KnowledgeSettings
from incidentpilot.knowledge.store import QdrantStore, StoredPoint
from incidentpilot.llm import LLMClient, LLMSettings
from incidentpilot.workflow.checkpoint import postgres_connection
from incidentpilot.workflow.settings import WorkflowSettings

logger = logging.getLogger(__name__)
DIMENSIONS = 1024


def build(
    settings: KnowledgeSettings,
    llm: LLMClient,
    store: QdrantStore,
    resolutions: list[Chunk] | None = None,
) -> list[Chunk]:
    splits: dict[str, str] = json.loads(settings.splits_file.read_text(encoding="utf-8"))
    chunks = runbook_chunks(load()) + history_chunks(settings.history_reports_dir, splits)
    chunks += resolutions or []
    points = [
        StoredPoint(chunk_id=c.chunk_id, vector=llm.embed(c.text).vector, payload=c.model_dump())
        for c in chunks
    ]
    if any(len(p.vector) != DIMENSIONS for p in points):
        raise ValueError(f"embeddings must have {DIMENSIONS} dimensions")
    store.recreate(DIMENSIONS)
    store.upsert(points)
    return chunks


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    settings = KnowledgeSettings()
    llm = LLMClient(LLMSettings())
    store = QdrantStore(settings.qdrant_url, settings.qdrant_collection)
    with postgres_connection(WorkflowSettings()) as conn:
        memory.setup(conn)
        resolutions = memory.stored_chunks(conn)
    started = time.monotonic()
    try:
        chunks = build(settings, llm, store, resolutions)
    finally:
        llm.close()
        store.close()
    kinds: dict[str, int] = {}
    for chunk in chunks:
        kinds[chunk.source_type] = kinds.get(chunk.source_type, 0) + 1
    logger.info(
        "indexed %d chunks %s into %s in %.0f s",
        len(chunks),
        kinds,
        settings.qdrant_collection,
        time.monotonic() - started,
    )


if __name__ == "__main__":
    main()

"""Rebuild the knowledge collection: runbook steps and history-split reports.

uv run python -m incidentpilot.knowledge.index
"""

import json
import logging
import time

from incidentpilot.knowledge.documents import Chunk, history_chunks, runbook_chunks
from incidentpilot.knowledge.runbooks import load
from incidentpilot.knowledge.settings import KnowledgeSettings
from incidentpilot.knowledge.store import QdrantStore, StoredPoint
from incidentpilot.llm import LLMClient, LLMSettings

logger = logging.getLogger(__name__)
DIMENSIONS = 1024


def build(settings: KnowledgeSettings, llm: LLMClient, store: QdrantStore) -> list[Chunk]:
    splits: dict[str, str] = json.loads(settings.splits_file.read_text(encoding="utf-8"))
    chunks = runbook_chunks(load()) + history_chunks(settings.history_reports_dir, splits)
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
    started = time.monotonic()
    try:
        chunks = build(settings, llm, store)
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

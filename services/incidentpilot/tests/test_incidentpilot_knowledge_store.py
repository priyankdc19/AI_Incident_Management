"""Against the running Qdrant (`.\\tasks.ps1 mcp-check`): only runbooks and history reports."""

import json

import pytest

from incidentpilot.knowledge.settings import KnowledgeSettings
from incidentpilot.knowledge.store import QdrantStore

pytestmark = pytest.mark.stack


def test_no_dev_validation_or_test_run_is_in_qdrant() -> None:
    settings = KnowledgeSettings()
    splits: dict[str, str] = json.loads(settings.splits_file.read_text(encoding="utf-8"))
    store = QdrantStore(settings.qdrant_url, settings.qdrant_collection)
    try:
        payloads = store.payloads()
    finally:
        store.close()
    assert payloads, "build the index first: uv run python -m incidentpilot.knowledge.index"
    assert {p["source_type"] for p in payloads} <= {"runbook", "history_report"}
    history = [p for p in payloads if p["source_type"] == "history_report"]
    assert len(history) == 77
    assert all(splits[p["doc_id"].removeprefix("history-")] == "history" for p in history)
    text = json.dumps(payloads)
    held_out = [b for b, split in splits.items() if split != "history" and b in text]
    assert held_out == []

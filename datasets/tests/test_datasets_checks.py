import gzip
import json
from pathlib import Path
from typing import Any

from incident_datasets.checks import incomplete, leak_hits, max_gap


def test_max_gap_counts_window_edges() -> None:
    assert max_gap([5.0, 10.0, 15.0], 0.0, 20.0) == 5.0
    assert max_gap([5.0, 40.0], 0.0, 45.0) == 35.0
    assert max_gap([], 0.0, 30.0) == 30.0


def test_incomplete_needs_metrics_and_enough_db_samples() -> None:
    metrics: dict[str, Any] = {"queries": {"api_up": {"result": {"result": [{"values": []}]}}}}
    empty: dict[str, Any] = {"queries": {"api_up": {"result": {"result": []}}}}
    assert incomplete(metrics, [{}] * 60) == []
    assert incomplete(empty, [{}] * 60) == ["no metrics"]
    assert incomplete(metrics, [{}] * 10) == ["10 database samples"]


def _bundle(tmp_path: Path, line: str) -> Path:
    (tmp_path / "config.json").write_text(json.dumps({"flags": {"conn_reuse_v2": False}}))
    text = json.dumps({"line": line}) + "\n"
    (tmp_path / "logs.jsonl.gz").write_bytes(gzip.compress(text.encode()))
    return tmp_path


def test_clean_bundle_has_no_leaks(tmp_path: Path) -> None:
    assert leak_hits(_bundle(tmp_path, "GET /api/companies 200"), ["1234567"]) == []


def test_banned_words_and_label_values_are_found(tmp_path: Path) -> None:
    assert leak_hits(_bundle(tmp_path, "worker paused by operator"), [])
    assert leak_hits(_bundle(tmp_path, "batch 1234567 done"), ["1234567"])
    assert leak_hits(_bundle(tmp_path, "batch 91234567 done"), ["1234567"]) == []

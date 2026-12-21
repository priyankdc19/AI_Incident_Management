"""Per-run quality checks (docs/DATASETS.md 6.1) and the bundle leakage scan (6.2)."""

import gzip
import json
import re
from collections.abc import Iterator
from itertools import pairwise
from pathlib import Path
from typing import Any

from fault_controller.leak_words import leaks

MAX_SCRAPE_GAP_S = 15.0
MIN_DB_SAMPLES = 50


def max_gap(times: list[float], start: float, end: float) -> float:
    """Longest stretch without a sample inside [start, end], counting both edges."""
    points = [start, *sorted(t for t in times if start <= t <= end), end]
    return max(b - a for a, b in pairwise(points))


def incomplete(metrics: dict[str, Any], db_samples: list[dict[str, Any]]) -> list[str]:
    problems = []
    if not any(query["result"]["result"] for query in metrics["queries"].values()):
        problems.append("no metrics")
    if len(db_samples) < MIN_DB_SAMPLES:
        problems.append(f"{len(db_samples)} database samples")
    return problems


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)
    elif value is not None:
        yield str(value)


def bundle_strings(bundle_dir: Path) -> Iterator[tuple[str, str]]:
    for path in sorted(bundle_dir.iterdir()):
        raw = path.read_bytes()
        text = (gzip.decompress(raw) if path.suffix == ".gz" else raw).decode("utf-8")
        lines = text.splitlines() if path.name.endswith((".jsonl", ".jsonl.gz")) else [text]
        docs = [json.loads(line) for line in lines if line]
        for doc in docs:
            for value in _strings(doc):
                yield path.name, value


def leak_hits(bundle_dir: Path, secrets: list[str]) -> list[str]:
    """Banned words, and any label value (run id, seeds, cause text) found in the bundle."""
    pattern = re.compile(r"\b(" + "|".join(re.escape(secret) for secret in secrets) + r")\b")
    hits = []
    for name, value in bundle_strings(bundle_dir):
        if leaks([value]) or (secrets and pattern.search(value)):
            hits.append(f"{name}: {value[:120]}")
    return hits

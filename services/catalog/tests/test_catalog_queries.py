import re
from pathlib import Path

from incident_catalog.queries import QUERIES

ROOT = Path(__file__).resolve().parents[3]


def test_query_set_matches_the_documented_table() -> None:
    text = (ROOT / "docs" / "DATASETS.md").read_text(encoding="utf-8")
    section = text.split("### 3.2", 1)[1].split("### 3.3", 1)[0]
    documented = set(re.findall(r"`(\w+)`", "".join(re.findall(r"^\| ([^|]+) \|", section, re.M))))
    assert documented == set(QUERIES)


def test_queries_read_only_demo_metrics() -> None:
    for expr in QUERIES.values():
        assert "demo-api" in expr or "demo-worker" in expr or expr == "ALERTS"

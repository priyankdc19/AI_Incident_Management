"""The hidden labels, for scoring only. Imported by `incidentpilot.evals.score` after every
workflow run of an evaluation has finished; nothing else in IncidentPilot may import it (AGENTS.md).
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from incidentpilot.knowledge.settings import ROOT, KnowledgeSettings

LABELS = ROOT / "datasets" / "output" / "labels" / "labels.jsonl"
# owner-approved, one per fault (decision 70)
SEVERITIES = ROOT / "datasets" / "manifests" / "expected_severity.json"
# owner-approved, the tools that can show each fault's separating evidence (decision 71)
TOOL_RULE = ROOT / "datasets" / "manifests" / "discriminating_tools.json"


class Label(BaseModel):
    """The fields scoring uses (the full record is `incident_datasets.schema.Label`)."""

    bundle_id: str
    split: str
    fault_type: str
    group: str
    held_out: bool
    root_cause_code: str
    expected_proposal: dict[str, Any]
    alert: str
    # from the owner-approved table, not the recorded label
    severity: str


def load_labels(path: Path = LABELS, severities: Path = SEVERITIES) -> dict[str, Label]:
    severity = json.loads(severities.read_text(encoding="utf-8"))["severity"]
    rows = (json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line)
    return {
        row["bundle_id"]: Label.model_validate(row | {"severity": severity[row["fault_type"]]})
        for row in rows
    }


@dataclass(frozen=True)
class Truth:
    """Everything scoring compares with: the labels, the tool rule (None until approved) and the
    root cause of each history report, for retrieval recall."""

    labels: dict[str, Label]
    tool_rule: dict[str, frozenset[str]] | None
    history_causes: dict[str, str]


def load_tool_rule(path: Path = TOOL_RULE) -> dict[str, frozenset[str]] | None:
    if not path.exists():
        return None
    rule = json.loads(path.read_text(encoding="utf-8"))["tools"]
    return {fault: frozenset(tools) for fault, tools in rule.items()}


def history_causes(folder: Path | None = None) -> dict[str, str]:
    """`doc_id` of each history report in the knowledge base, with its incident's root cause."""
    folder = folder or KnowledgeSettings().history_reports_dir
    reports = (json.loads(p.read_text(encoding="utf-8")) for p in folder.glob("*.json"))
    return {f"history-{r['bundle_id']}": r["root_cause_code"] for r in reports}


def load_truth() -> Truth:
    return Truth(load_labels(), load_tool_rule(), history_causes())

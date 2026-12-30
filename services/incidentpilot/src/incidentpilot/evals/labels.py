"""The hidden labels, for scoring only. Imported by `incidentpilot.evals.score` after every
workflow run of an evaluation has finished; nothing else in IncidentPilot may import it (AGENTS.md).
"""

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from incidentpilot.knowledge.settings import ROOT

LABELS = ROOT / "datasets" / "output" / "labels" / "labels.jsonl"
# owner-approved, one per fault (decision 70)
SEVERITIES = ROOT / "datasets" / "manifests" / "expected_severity.json"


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

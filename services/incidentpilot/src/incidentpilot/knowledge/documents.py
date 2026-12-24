"""What goes into Qdrant: runbook steps and history-split reports, as short chunks with metadata.

IMPORTANT: only reports whose bundle is in the history split are indexed; anything else is refused.
Evaluation runs never write long-term memory (AGENTS.md).
"""

import json
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from incidentpilot.knowledge.runbooks import ALERTS, Runbook

SourceType = Literal["runbook", "history_report", "verified_resolution"]
STEP = re.compile(r"\n(?=\d+\. )")


class Chunk(BaseModel):
    chunk_id: str
    doc_id: str
    source_type: SourceType
    split: str
    title: str
    text: str
    alert: str
    service: str
    category: str
    severity: str


class NotHistoryError(ValueError):
    """A report from a non-history bundle was offered for indexing."""


def runbook_chunks(runbooks: list[Runbook]) -> list[Chunk]:
    """One chunk per numbered step, each prefixed with the runbook's title so it reads alone."""
    chunks = []
    for runbook in runbooks:
        for number, step in enumerate(STEP.split("\n" + runbook.body.strip()), start=0):
            if not step.strip():
                continue
            chunks.append(
                Chunk(
                    chunk_id=f"{runbook.doc_id}#{number}",
                    doc_id=runbook.doc_id,
                    source_type="runbook",
                    split="none",
                    title=runbook.title,
                    text=f"{runbook.title} ({runbook.alert})\n{step.strip()}",
                    alert=runbook.alert,
                    service=runbook.service,
                    category=runbook.category,
                    severity=runbook.severity,
                )
            )
    return chunks


def history_chunks(reports: Path, splits: dict[str, str]) -> list[Chunk]:
    """One chunk per history report: what was seen, what it was, how it was fixed."""
    chunks = []
    for path in sorted(reports.glob("*.json")):
        item = json.loads(path.read_text(encoding="utf-8"))
        bundle_id = item["bundle_id"]
        if splits.get(bundle_id) != "history":
            raise NotHistoryError(f"{path.name} is not from the history split")
        report = item["report"]
        info = ALERTS[item["alert"]]
        evidence = "\n".join(f"- {line}" for line in report["evidence"])
        text = (
            f"{report['title']}\nAlert: {item['alert']}\n{report['summary']}\nEvidence:\n{evidence}"
            f"\nRoot cause: {report['root_cause']}\nFix: {report['fix']}"
        )
        chunks.append(
            Chunk(
                chunk_id=f"history-{bundle_id}#0",
                doc_id=f"history-{bundle_id}",
                source_type="history_report",
                split="history",
                title=report["title"],
                text=text,
                alert=item["alert"],
                service=info.service,
                category=info.category,
                severity=info.severity,
            )
        )
    return chunks

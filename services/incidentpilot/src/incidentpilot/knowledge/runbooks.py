"""Runbooks: one per alert, in `docs/runbooks/`, as diagnostic decision trees (Phase 4.3).

A runbook is markdown with a small header block of `key: value` lines between `---` lines. The code
checks here run before a runbook is accepted and again in the tests.
"""

import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

RUNBOOKS = Path(__file__).parents[5] / "docs" / "runbooks"
Severity = Literal["critical", "high", "medium"]


class AlertInfo(BaseModel):
    alert: str
    service: str
    category: str
    severity: Severity
    summary: str


# From infra/prometheus/alerts.yml; severity is ours (the rules carry none).
ALERTS: dict[str, AlertInfo] = {
    a.alert: a
    for a in [
        AlertInfo(
            alert="ApiUnavailable",
            service="demo-api",
            category="availability",
            severity="critical",
            summary="The demo API is not answering health scrapes.",
        ),
        AlertInfo(
            alert="ApiHighErrorRate",
            service="demo-api",
            category="errors",
            severity="high",
            summary="More than 5% of demo API requests are failing with server errors.",
        ),
        AlertInfo(
            alert="ApiHighLatency",
            service="demo-api",
            category="latency",
            severity="high",
            summary="The 95th percentile of demo API request time is above 1 second.",
        ),
        AlertInfo(
            alert="JobFailureRate",
            service="demo-worker",
            category="errors",
            severity="high",
            summary="More than 20% of background jobs are failing.",
        ),
        AlertInfo(
            alert="JobBacklogGrowing",
            service="demo-worker",
            category="backlog",
            severity="medium",
            summary="Background jobs are queuing up faster than they are processed.",
        ),
        AlertInfo(
            alert="ReconciliationMismatch",
            service="demo-worker",
            category="data",
            severity="high",
            summary="Reconciliation found records that do not balance.",
        ),
    ]
}

# Words that would tell the agent incidents are staged. Runbooks may name general causes (lock
# contention, a connection leak), as any SRE document does; they may not talk about the test bench.
STAGING = re.compile(
    r"\b(fault controller|fault injection|inject(ed|s|ing)?|chaos|sabotage|staged|simulated|"
    r"ground truth|test bench|campaign)\b",
    re.IGNORECASE,
)
CODE = re.compile(r"`([a-z]+(?:_[a-z0-9]+)+)`")


class Runbook(BaseModel):
    doc_id: str
    alert: str
    service: str
    category: str
    severity: Severity
    generated_by: str
    reviewed_by: str
    prompt_version: str
    title: str
    body: str


def file_name(alert: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "-", alert).lower() + ".md"


def render(runbook: Runbook) -> str:
    header = "\n".join(
        f"{key}: {getattr(runbook, key)}"
        for key in (
            "doc_id",
            "alert",
            "service",
            "category",
            "severity",
            "generated_by",
            "reviewed_by",
            "prompt_version",
        )
    )
    return f"---\n{header}\n---\n\n# {runbook.title}\n\n{runbook.body.strip()}\n"


def parse(text: str) -> Runbook:
    _, header, rest = text.split("---\n", 2)
    fields = dict(line.split(": ", 1) for line in header.strip().splitlines())
    title, body = rest.strip().split("\n", 1)
    return Runbook.model_validate(
        fields | {"title": title.removeprefix("# "), "body": body.strip()}
    )


def load(directory: Path = RUNBOOKS) -> list[Runbook]:
    return [parse(p.read_text(encoding="utf-8")) for p in sorted(directory.glob("*.md"))]


def problems(body: str, allowed: set[str]) -> list[str]:
    """Code checks: every quoted snake_case name is a real tool, parameter, query id or catalog
    action, and nothing says incidents are staged. Specific flag or setting names are not allowed:
    the agent reads them from the tools, the runbook only says where to look."""
    found = [f"unknown name `{name}`" for name in CODE.findall(body) if name not in allowed]
    found += [f"staging word '{m.group(0)}'" for m in STAGING.finditer(body)]
    return found

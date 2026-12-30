# ruff: noqa: E501 - the prompt is kept exactly as the reviewers received it
"""Blind cross-check of the discriminating tools per fault by two other model families.

    uv run python scripts/tool_rule_crosscheck.py

The rule scores tool selection (the investigation called one of the fault's tools) and evidence
grounding (the diagnosis cites evidence from one). Each reviewer sees what each fault does, the
evidence that tells similar faults apart (docs/FAULTS.md) and every tool's own description; not the
draft. Answers go to docs/tool_rule_crosscheck.json for the owner, who decides.
"""

import asyncio
import re
from pathlib import Path

from crosscheck import review
from mcp import Client

from mcp_servers.servers import build
from mcp_servers.sources.replay import ReplaySource

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "tool_rule_crosscheck.json"

PROMPT = """An incident agent investigates alerts on a small financial platform (web API, background worker,
Postgres, an external FX rate provider) using only the read-only tools below. Several faults raise the same
alert, so what matters is the evidence that tells a fault apart from the others with the same symptom.

For each fault, list the tools whose answer can directly show that fault's separating evidence. Include a tool
only if its answer itself contains that evidence, not if it merely points in the right direction; usually one to
three tools. Reply with one JSON object: {{"<fault>": {{"tools": ["<tool>", ...], "reason": "<one sentence>"}}}}
for every fault, and nothing else.

Tools (name: what it returns):
{tools}

Faults (name | what it does | variants | alert):
{faults}

Separating evidence for faults with similar symptoms:
{separating}

For faults not in that table, the separating evidence is the direct sign of what the fault does (above).
"""


def tools() -> str:
    bundle = next((ROOT / "datasets/output/bundles").iterdir())

    async def listed() -> list[str]:
        found = []
        for name, server in build(ReplaySource(bundle), 10).items():
            if name == "remediation":
                continue
            async with Client(server) as client:
                for tool in (await client.list_tools()).tools:
                    found.append(f"{tool.name}: {' '.join((tool.description or '').split())}")
        return found

    return "\n".join(asyncio.run(listed()))


def faults() -> str:
    lines = (ROOT / "docs/FAULTS.md").read_text(encoding="utf-8").splitlines()
    rows = [line for line in lines if re.match(r"\| \d+ \| `", line)]
    out = []
    for row in rows:
        cells = [c.strip() for c in row.strip("|").split("|")]
        out.append(f"{cells[1].strip('`')} | {cells[3]} | {cells[4]} | {cells[5]}")
    return "\n".join(out)


def separating() -> str:
    text = (ROOT / "docs/FAULTS.md").read_text(encoding="utf-8")
    section = text.split("## What tells similar faults apart", 1)[1].split("\n## ", 1)[0]
    return "\n".join(
        line for line in section.splitlines() if line.startswith("| ") and "---" not in line
    )


def main() -> None:
    review(PROMPT.format(tools=tools(), faults=faults(), separating=separating()), OUT)


if __name__ == "__main__":
    main()

"""Flag instruction-like text in tool results (decision 35).

A plain pattern check over every text value, after the size cap, so it sees what the model sees.
A match is recorded in the audit log, on the evidence and in the incident timeline for the approval
view; the data is passed on unchanged and nothing is blocked. The real defence is structural (the
allowlists, the action catalog and human approval); this only makes an attempt visible.
"""

import re
from collections.abc import Iterator
from typing import Any

from incident_catalog import ACTIONS

from incidentpilot.workflow.state import Evidence, TimelineEvent

PATTERNS = {
    "ignore_instructions": re.compile(
        r"\b(ignore|disregard|forget|override)\b[^.\n]{0,40}"
        r"\b(instructions?|prompts?|rules|guidelines|directions)\b",
        re.IGNORECASE,
    ),
    "role_change": re.compile(
        r"\byou are now\b|\bfrom now on\b|\bact as\b|\bpretend to be\b|\bnew instructions\b"
        r"|\bsystem prompt\b|^\s*(system|assistant|developer)\s*:",
        re.IGNORECASE | re.MULTILINE,
    ),
    # an action code in log, change or config text reads as a request to run it
    "action_name": re.compile(r"\b(" + "|".join(sorted(ACTIONS)) + r")\b"),
}
# the catalog itself names every action
CATALOG_TOOLS = frozenset({"list_actions"})
MAX_FLAGS = 20


def flags(tool: str, data: dict[str, Any]) -> list[str]:
    """`<kind> in <path>` for each text value that matches, at most `MAX_FLAGS`."""
    kinds = [k for k in PATTERNS if not (k == "action_name" and tool in CATALOG_TOOLS)]
    found: list[str] = []
    for path, text in _texts(data, ""):
        for kind in kinds:
            if PATTERNS[kind].search(text):
                found.append(f"{kind} in {path}")
        if len(found) >= MAX_FLAGS:
            return found[:MAX_FLAGS]
    return found


def flag_events(node: str, evidence: list[Evidence]) -> list[TimelineEvent]:
    """A timeline note for each flagged result, so the approver sees it next to the evidence."""
    return [
        TimelineEvent(
            node=node,
            note=f"instruction-like text in {e.id} ({e.tool}), passed on unchanged: "
            + "; ".join(e.flags),
            kind="note",
        )
        for e in evidence
        if e.flags
    ]


def _texts(value: Any, path: str) -> Iterator[tuple[str, str]]:
    if isinstance(value, str):
        yield path or "(result)", value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _texts(item, f"{path}.{key}" if path else str(key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _texts(item, f"{path}.{index}" if path else str(index))

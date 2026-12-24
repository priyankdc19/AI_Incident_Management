"""Prompt building shared by every agent (decisions 35 and 43).

The system prompt is the fixed part: the versioned instructions, the untrusted-data rule and the
output schema, byte-identical across calls so the provider can cache it. The user message is the
changing part, and everything in it that does not come from our own code is inside an
`<untrusted>` block.
"""

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from incidentpilot.untrusted import fence

__all__ = ["compact", "fence", "load", "system_prompt"]

PROMPTS = Path(__file__).parents[3] / "prompts"
UNTRUSTED_RULE = "shared/untrusted-v1.md"


def load(name: str) -> str:
    return (PROMPTS / name).read_text(encoding="utf-8").strip()


def system_prompt(agent: str, version: str, output: type[BaseModel] | None = None) -> str:
    parts = [load(f"{agent}/{version}.md"), load(UNTRUSTED_RULE)]
    if output is not None:
        schema = compact(output.model_json_schema())
        parts.append(
            f"## Output\n\nReply with one JSON object that matches this JSON schema:\n{schema}"
        )
    return "\n\n".join(parts)


def compact(value: Any) -> str:
    """JSON without spaces, with empty and null fields dropped (decision 43)."""
    return json.dumps(_prune(value), separators=(",", ":"), ensure_ascii=False, default=str)


def _prune(value: Any) -> Any:
    if isinstance(value, dict):
        pruned = {k: _prune(v) for k, v in value.items()}
        return {k: v for k, v in pruned.items() if v not in (None, "", [], {})}
    if isinstance(value, list):
        return [_prune(v) for v in value]
    return value

"""How each tool call is made: a timeout, retries for transient failures only, and a cap on the
result size before any model sees it (decision 42)."""

import json
from dataclasses import dataclass

from incidentpilot.agents.tools import ToolResult
from incidentpilot.workflow.settings import WorkflowSettings


class ToolUnavailableError(Exception):
    """A tool kept failing for a transient reason after every retry."""

    def __init__(self, tool: str, attempts: int) -> None:
        super().__init__(f"tool {tool} unavailable after {attempts} attempts")


@dataclass(frozen=True)
class CallPolicy:
    # The MCP server stops a tool after 10 s; the client waits a little longer for that reply.
    timeout_s: float = 12.0
    retries: int = 2
    backoff_s: float = 1.0
    max_chars: int = 16_000

    @classmethod
    def from_settings(cls, settings: WorkflowSettings) -> "CallPolicy":
        return cls(
            timeout_s=settings.harness_tool_timeout_s,
            retries=settings.harness_tool_retries,
            max_chars=settings.harness_result_max_chars,
        )


def cap(result: ToolResult, max_chars: int) -> ToolResult:
    text = json.dumps(result.data, separators=(",", ":"), ensure_ascii=False, default=str)
    if len(text) <= max_chars:
        return result
    note = f"result cut from {len(text)} to {max_chars} characters by the harness"
    return ToolResult(result.ok, {"truncated": text[:max_chars], "note": note})

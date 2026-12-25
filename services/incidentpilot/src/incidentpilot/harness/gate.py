"""A step's view of the MCP tools: it lists and calls only the tools on its allowlist."""

import logging
from typing import Any, Protocol

from incidentpilot.agents.tools import Mode, ToolResult
from incidentpilot.harness.allowlist import ALLOWED, SERVERS, Step

logger = logging.getLogger(__name__)


class Tools(Protocol):
    mode: Mode

    def specs(self, servers: tuple[str, ...]) -> list[dict[str, Any]]: ...

    def call(self, tool: str, args: dict[str, Any]) -> ToolResult: ...


class StepTools:
    def __init__(self, tools: Tools, step: Step) -> None:
        self.tools, self.step = tools, step
        self.allowed = ALLOWED[step]

    @property
    def mode(self) -> Mode:
        return self.tools.mode

    def specs(self) -> list[dict[str, Any]]:
        listed = self.tools.specs(SERVERS)
        return [s for s in listed if s["function"]["name"] in self.allowed]

    def call(self, tool: str, args: dict[str, Any]) -> ToolResult:
        if tool not in self.allowed:
            logger.warning("refused %s for step %s: not on its allowlist", tool, self.step)
            return ToolResult(ok=False, data={"error": f"refused: {tool} is not allowed here"})
        return self.tools.call(tool, args)

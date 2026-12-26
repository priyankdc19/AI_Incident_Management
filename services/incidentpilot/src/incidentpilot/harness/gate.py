"""A step's view of the MCP tools: it lists and calls only the tools on its allowlist, checks the
arguments against the tool's input schema, and calls with the policy's timeout, retries and result
cap."""

import logging
import time
from typing import Any, Protocol

from incidentpilot.agents.tools import Mode, ToolResult
from incidentpilot.harness.allowlist import ALLOWED, SERVERS, Step
from incidentpilot.harness.policy import CallPolicy, ToolUnavailableError, cap
from incidentpilot.harness.schema import ArgsCheck

logger = logging.getLogger(__name__)


class Tools(Protocol):
    mode: Mode

    def specs(self, servers: tuple[str, ...]) -> list[dict[str, Any]]: ...

    def call(
        self, tool: str, args: dict[str, Any], timeout_s: float | None = None
    ) -> ToolResult: ...


class StepTools:
    def __init__(self, tools: Tools, step: Step, policy: CallPolicy | None = None) -> None:
        self.tools, self.step = tools, step
        self.policy = policy or CallPolicy()
        self.allowed = ALLOWED[step]
        self._checks: dict[str, ArgsCheck] = {}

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
        problem = self._check(tool).problem(args)
        if problem:
            logger.warning("refused %s for step %s: invalid arguments", tool, self.step)
            return ToolResult(ok=False, data={"error": f"refused: invalid arguments: {problem}"})
        policy = self.policy
        for attempt in range(policy.retries + 1):
            result = self.tools.call(tool, args, policy.timeout_s)
            if not result.transient:
                return cap(result, policy.max_chars)
            if attempt < policy.retries:
                logger.warning("retrying %s after a transient failure", tool)
                time.sleep(policy.backoff_s * (attempt + 1))
        raise ToolUnavailableError(tool, policy.retries + 1)

    def _check(self, tool: str) -> ArgsCheck:
        if tool not in self._checks:
            spec = next(s for s in self.specs() if s["function"]["name"] == tool)
            self._checks[tool] = ArgsCheck(spec["function"]["parameters"])
        return self._checks[tool]

"""A step's view of the MCP tools: it lists and calls only the tools on its allowlist, checks the
arguments against the tool's input schema, calls with the policy's timeout, retries and result
cap, flags instruction-like text in results, and writes every call, refusals included,
to the audit log."""

import logging
import time
from dataclasses import replace
from typing import Any, Protocol

from incidentpilot import tracing
from incidentpilot.agents.tools import Mode, ToolResult
from incidentpilot.harness.allowlist import ALLOWED, CHANGES, SERVERS, Step
from incidentpilot.harness.audit import AuditEntry, AuditLog, Outcome
from incidentpilot.harness.injection import flags
from incidentpilot.harness.policy import CallPolicy, ToolUnavailableError, cap
from incidentpilot.harness.schema import ArgsCheck
from incidentpilot.redact import redact

logger = logging.getLogger(__name__)


class Tools(Protocol):
    mode: Mode

    def specs(self, servers: tuple[str, ...]) -> list[dict[str, Any]]: ...

    def call(
        self, tool: str, args: dict[str, Any], timeout_s: float | None = None
    ) -> ToolResult: ...


class StepTools:
    def __init__(
        self, tools: Tools, step: Step, audit: AuditLog, policy: CallPolicy | None = None
    ) -> None:
        self.tools, self.step, self.audit = tools, step, audit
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
        with tracing.span(tool, "tool", input=redact(args), metadata={"step": self.step}) as span:
            result = self._call(tool, args)
            level = "DEFAULT" if result.ok else "WARNING"
            meta = {"step": self.step, "ok": result.ok, "flags": list(result.flags)}
            span.update(output=result.data, metadata=meta, level=level)
            return result

    def _call(self, tool: str, args: dict[str, Any]) -> ToolResult:
        if tool not in self.allowed:
            logger.warning("refused %s for step %s: not on its allowlist", tool, self.step)
            return self._refuse(tool, args, f"refused: {tool} is not allowed here")
        problem = self._check(tool).problem(args)
        if problem:
            logger.warning("refused %s for step %s: invalid arguments", tool, self.step)
            return self._refuse(tool, args, f"refused: invalid arguments: {problem}")
        if tool in CHANGES:
            # written first, so a crash during the change still leaves a record of it
            self._record(tool, args, "requested")
        policy = self.policy
        attempt = 1
        result = self.tools.call(tool, args, policy.timeout_s)
        while result.transient and attempt <= policy.retries:
            logger.warning("retrying %s after a transient failure", tool)
            time.sleep(policy.backoff_s * attempt)
            attempt += 1
            result = self.tools.call(tool, args, policy.timeout_s)
        if not result.reached:
            self._record(tool, args, "unavailable", attempt, result.data)
            raise ToolUnavailableError(tool, attempt)
        # A data source that stays down is evidence (it is often the incident), so the agent
        # gets that answer; only a tool server that cannot be reached stops the step.
        result = cap(result, policy.max_chars)
        result = replace(result, flags=tuple(flags(tool, result.data)))
        if result.flags:
            logger.warning("instruction-like text in %s: %s", tool, list(result.flags))
        outcome: Outcome = "ok" if result.ok else "error"
        self._record(tool, args, outcome, attempt, result.data, result.flags)
        return result

    def _refuse(self, tool: str, args: dict[str, Any], error: str) -> ToolResult:
        result = ToolResult(ok=False, data={"error": error})
        self._record(tool, args, "refused", 0, result.data)
        return result

    def _record(
        self,
        tool: str,
        args: dict[str, Any],
        outcome: Outcome,
        attempts: int = 0,
        result: dict[str, Any] | None = None,
        found: tuple[str, ...] = (),
    ) -> None:
        entry = AuditEntry(
            actor=f"agent:{self.step}",
            action="tool_call",
            outcome=outcome,
            tool=tool,
            args=redact(args),
            attempts=attempts,
            result=result or {},
            flags=found,
        )
        self.audit.record(entry)

    def _check(self, tool: str) -> ArgsCheck:
        if tool not in self._checks:
            spec = next(s for s in self.specs() if s["function"]["name"] == tool)
            self._checks[tool] = ArgsCheck(spec["function"]["parameters"])
        return self._checks[tool]

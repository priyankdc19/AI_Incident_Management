"""MCP tool access for agents: the same tools live (HTTP, port 8010) or over a recorded bundle
(replay).

Agents never use this directly: each wraps it in `harness.gate.StepTools`, which lists and calls
only the tools on that step's allowlist (SPEC 5.2).
"""

import asyncio
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import httpx
import httpx2
from mcp import Client

logger = logging.getLogger(__name__)

Mode = Literal["live", "replay"]
TRANSIENT_CODES = frozenset({"timeout", "source_unavailable"})
UNREACHABLE = "the tool server did not answer"


@dataclass(frozen=True)
class ToolResult:
    ok: bool
    data: dict[str, Any]
    # a failure worth retrying: the server or its data source did not answer in time
    transient: bool = False
    # False when the MCP server itself could not be reached (as opposed to a data source behind it)
    reached: bool = True
    # instruction-like text found by the harness (`harness.injection`); the data is unchanged
    flags: tuple[str, ...] = ()


def _transient(error: BaseException) -> bool:
    if isinstance(error, BaseExceptionGroup):
        return all(_transient(e) for e in error.exceptions)
    # the MCP client makes its requests with httpx2
    transient = TimeoutError | ConnectionError | httpx.TransportError | httpx2.TransportError
    return isinstance(error, transient)


def _off_schema(error: BaseException) -> bool:
    """The MCP client checks every answer against the tool's listed output schema."""
    if isinstance(error, BaseExceptionGroup):
        return any(_off_schema(e) for e in error.exceptions)
    return isinstance(error, RuntimeError) and str(error).startswith("Invalid structured content")


class McpTools:
    """Sync access to MCP servers; targets are in-process servers (replay) or URLs (live)."""

    def __init__(self, targets: dict[str, Any], mode: Mode) -> None:
        self.targets, self.mode = targets, mode
        self._specs: dict[str, list[dict[str, Any]]] = {}
        self._server_of: dict[str, str] = {}

    @classmethod
    def live(cls, base_url: str) -> "McpTools":
        names = ("metrics", "logs", "platform", "remediation")
        return cls({n: f"{base_url.rstrip('/')}/{n}/mcp" for n in names}, "live")

    @classmethod
    def replay(cls, bundle: Path, timeout_s: float = 10.0) -> "McpTools":
        from mcp_servers.servers import build
        from mcp_servers.sources.replay import ReplaySource

        return cls(dict(build(ReplaySource(bundle), timeout_s)), "replay")

    def specs(self, servers: tuple[str, ...]) -> list[dict[str, Any]]:
        """OpenAI-style function specs for the servers' tools, in a stable order."""
        found: list[dict[str, Any]] = []
        for server in servers:
            if server not in self._specs:
                self._specs[server] = asyncio.run(self._list(server))
            found += self._specs[server]
        return found

    async def _list(self, server: str) -> list[dict[str, Any]]:
        async with Client(self.targets[server]) as client:
            listed = await client.list_tools()
        specs = []
        for tool in sorted(listed.tools, key=lambda t: t.name):
            self._server_of[tool.name] = server
            parameters = tool.input_schema
            specs.append(
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description or "",
                        "parameters": parameters,
                    },
                }
            )
        return specs

    def call(self, tool: str, args: dict[str, Any], timeout_s: float | None = None) -> ToolResult:
        server = self._server_of[tool]
        try:
            result = asyncio.run(self._call(server, tool, args, timeout_s))
        except Exception as error:
            if _off_schema(error):
                result = ToolResult(False, {"error": "the tool's answer did not match its schema"})
            elif _transient(error):
                result = ToolResult(False, {"error": UNREACHABLE}, transient=True, reached=False)
            else:
                raise
        logger.info(
            "tool %s source=%s ok=%s transient=%s", tool, self.mode, result.ok, result.transient
        )
        return result

    async def _call(
        self, server: str, tool: str, args: dict[str, Any], timeout_s: float | None
    ) -> ToolResult:
        async with asyncio.timeout(timeout_s), Client(self.targets[server]) as client:
            result = await client.call_tool(tool, args)
        if result.is_error:
            text = " ".join(getattr(c, "text", "") for c in result.content)
            return ToolResult(
                False, {"error": text}, transient=_error_code(text) in TRANSIENT_CODES
            )
        return ToolResult(ok=True, data=dict(result.structured_content or {}))


def _error_code(text: str) -> str | None:
    """Our servers send failures as {"code": ..., "message": ...}; the MCP library puts
    "Error executing tool <name>: " in front."""
    try:
        payload = json.loads(text[text.find("{") :])
    except json.JSONDecodeError:
        return None
    return payload.get("code") if isinstance(payload, dict) else None

"""MCP tool access for agents: the same tools live (HTTP, port 8010) or over a recorded bundle
(replay).

Each agent sees only the servers on its allowlist (SPEC 5.2). Phase 6's harness adds limits,
retries and the audit log around `call`; the third-party Prometheus server is not given to any
agent until the harness caps result sizes (decision 42).
"""

import asyncio
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from mcp import Client

logger = logging.getLogger(__name__)

Mode = Literal["live", "replay"]
INVESTIGATION = ("metrics", "logs", "platform")
VERIFICATION = ("metrics", "logs", "platform")
REMEDIATION_READ = ("list_actions",)


@dataclass(frozen=True)
class ToolResult:
    ok: bool
    data: dict[str, Any]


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

    def call(self, tool: str, args: dict[str, Any]) -> ToolResult:
        server = self._server_of[tool]
        result = asyncio.run(self._call(server, tool, args))
        logger.info("tool %s source=%s ok=%s", tool, self.mode, result.ok)
        return result

    async def _call(self, server: str, tool: str, args: dict[str, Any]) -> ToolResult:
        async with Client(self.targets[server]) as client:
            result = await client.call_tool(tool, args)
        if result.is_error:
            text = " ".join(getattr(c, "text", "") for c in result.content)
            return ToolResult(ok=False, data={"error": text})
        return ToolResult(ok=True, data=dict(result.structured_content or {}))

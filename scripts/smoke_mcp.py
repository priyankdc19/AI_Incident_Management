"""Real-call smoke test: list and call tools on the running MCP servers over HTTP (port 8010)."""

import asyncio
import json
import sys
from typing import Any

from mcp import Client

BASE = "http://127.0.0.1:8010"
CALLS: dict[str, list[tuple[str, dict[str, Any]]]] = {
    "metrics": [("get_service_metrics", {"service": "demo-api"}), ("get_dependency_health", {})],
    "logs": [("get_error_patterns", {"minutes": 10})],
    "platform": [("get_recent_changes", {}), ("get_service_config", {}), ("get_db_activity", {})],
    "remediation": [
        ("execute_action", {"action": "restart_service", "params": {"service": "api"}}),
    ],
}


async def run() -> None:
    for server, calls in CALLS.items():
        async with Client(f"{BASE}/{server}/mcp") as client:
            tools = [tool.name for tool in (await client.list_tools()).tools]
            print(f"{server}: {', '.join(tools)}")
            for tool, args in calls:
                result = await client.call_tool(tool, args)
                if result.is_error:
                    body = result.content[0].text  # type: ignore[union-attr]
                else:
                    body = json.dumps(result.structured_content)
                print(f"  {tool} error={result.is_error} {body[:160]}")


def main() -> int:
    try:
        asyncio.run(run())
    except OSError as exc:
        print(f"FAIL the MCP servers did not answer at {BASE}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

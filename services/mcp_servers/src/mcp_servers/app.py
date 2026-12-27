"""One process serving the four MCP servers over streamable HTTP (decision 41):
/metrics/mcp, /logs/mcp, /platform/mcp and /remediation/mcp on one port.

    uv run python -m mcp_servers.app
"""

import contextlib
import logging
from collections.abc import AsyncIterator

import uvicorn
from mcp.server.mcpserver import MCPServer
from starlette.applications import Starlette
from starlette.routing import Mount

from mcp_servers import log
from mcp_servers.execution import Executor
from mcp_servers.servers import build
from mcp_servers.settings import Settings
from mcp_servers.sources import Source
from mcp_servers.sources.live import LiveSource
from mcp_servers.sources.replay import ReplaySource

logger = logging.getLogger(__name__)


def create_source(settings: Settings) -> Source:
    if settings.mcp_source == "replay":
        if settings.mcp_bundle_dir is None:
            raise ValueError("MCP_BUNDLE_DIR is required in replay mode")
        return ReplaySource(settings.mcp_bundle_dir)
    return LiveSource(settings)


def create_app(servers: dict[str, MCPServer], host: str) -> Starlette:
    routes = [
        Mount(f"/{name}", server.streamable_http_app(host=host)) for name, server in servers.items()
    ]

    @contextlib.asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncIterator[None]:
        async with contextlib.AsyncExitStack() as stack:
            for server in servers.values():
                await stack.enter_async_context(server.session_manager.run())
            yield

    return Starlette(routes=routes, lifespan=lifespan)


def main() -> None:
    log.configure()
    settings = Settings()
    source = create_source(settings)
    bundle = settings.mcp_bundle_dir.name if settings.mcp_bundle_dir else None
    logger.info("starting", extra={"fields": {"source": source.mode, "bundle": bundle}})
    # only a live server can change anything; a replay server has no executor
    executor = Executor.from_settings(settings) if source.mode == "live" else None
    app = create_app(build(source, settings.tool_timeout_s, executor), settings.mcp_host)
    uvicorn.run(app, host=settings.mcp_host, port=settings.mcp_port, log_level="warning")


if __name__ == "__main__":
    main()

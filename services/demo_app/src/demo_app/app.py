"""FastAPI application factory for the Financial Data API."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import psycopg.errors
from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from demo_app import admin_api, api
from demo_app.db import Database
from demo_app.fx import FxClient, RateCache
from demo_app.runtime_config import ConfigWatcher, RuntimeConfig
from demo_app.settings import Settings

logger = logging.getLogger(__name__)


def _unavailable() -> JSONResponse:
    return JSONResponse(
        {"detail": "service temporarily unavailable"},
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
    )


async def _pool_timeout(_request: Request, _exc: Exception) -> JSONResponse:
    return _unavailable()


async def _database_error(_request: Request, exc: Exception) -> JSONResponse:
    if isinstance(exc, DBAPIError) and isinstance(exc.orig, psycopg.errors.QueryCanceled):
        return _unavailable()
    logger.error("database error", exc_info=exc)
    return JSONResponse(
        {"detail": "internal server error"}, status_code=status.HTTP_500_INTERNAL_SERVER_ERROR
    )


def create_app(
    settings: Settings | None = None, fx_transport: httpx.BaseTransport | None = None
) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        db = Database(
            settings.database_url(),
            settings.db_pool_size,
            settings.db_pool_timeout,
            settings.db_statement_timeout_ms,
        )
        config = RuntimeConfig(settings, db)
        config.refresh()
        watcher = ConfigWatcher(config, settings.config_refresh_seconds)
        watcher.start()
        fx_client = FxClient(settings.fx_base_url, settings.fx_timeout_seconds, fx_transport)
        app.state.settings, app.state.db, app.state.config = settings, db, config
        app.state.fx_client, app.state.rate_cache = fx_client, RateCache()
        yield
        watcher.stop()
        fx_client.close()
        db.dispose()

    app = FastAPI(title="Financial Data API", lifespan=lifespan)
    app.include_router(api.router)
    app.include_router(admin_api.router)
    app.add_exception_handler(PoolTimeoutError, _pool_timeout)
    app.add_exception_handler(DBAPIError, _database_error)
    return app

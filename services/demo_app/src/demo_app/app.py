"""FastAPI application factory for the Financial Data API."""

import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import httpx
import psycopg.errors
from fastapi import FastAPI, Request, Response, status
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from demo_app import admin_api, api
from demo_app.db import Database
from demo_app.fx import FxClient, RateCache
from demo_app.logging_setup import trace_id_var
from demo_app.metrics import (
    API_REGISTRY,
    DB_POOL_IN_USE,
    DB_POOL_SIZE,
    HTTP_IN_FLIGHT,
    HTTP_IN_FLIGHT_LIMIT,
    HTTP_REQUEST_DURATION,
    HTTP_REQUESTS,
)
from demo_app.runtime_config import ConfigWatcher, RuntimeConfig
from demo_app.settings import Settings

logger = logging.getLogger(__name__)

UNLOGGED_PATHS = ("/metrics", "/health")


def _unavailable() -> JSONResponse:
    return JSONResponse(
        {"detail": "service temporarily unavailable"},
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
    )


async def _pool_timeout(_request: Request, exc: Exception) -> JSONResponse:
    logger.error("database connection unavailable: %s", exc)
    return _unavailable()


async def _database_error(_request: Request, exc: Exception) -> JSONResponse:
    if isinstance(exc, DBAPIError) and isinstance(exc.orig, psycopg.errors.QueryCanceled):
        logger.error("database query canceled: %s", str(exc.orig).strip())
        return _unavailable()
    logger.error("database error", exc_info=exc)
    return JSONResponse(
        {"detail": "internal server error"}, status_code=status.HTTP_500_INTERNAL_SERVER_ERROR
    )


async def _observe(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Set the trace id, record request metrics and write one log line per request."""
    trace_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
    token = trace_id_var.set(trace_id)
    start = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        logger.exception("unhandled error")
        response = JSONResponse(
            {"detail": "internal server error"},
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )
    duration = time.perf_counter() - start
    route = request.scope.get("route")
    endpoint = getattr(route, "path", "unmatched")
    if endpoint not in UNLOGGED_PATHS:
        HTTP_REQUEST_DURATION.labels(endpoint).observe(duration)
        HTTP_REQUESTS.labels(endpoint, str(response.status_code)).inc()
        level = (
            logging.ERROR
            if response.status_code >= 500
            else logging.WARNING
            if response.status_code >= 400
            else logging.INFO
        )
        fields = {
            "endpoint": endpoint,
            "status": response.status_code,
            "duration_ms": round(duration * 1000, 1),
        }
        if getattr(request.state, "shed", False):
            fields["rejected"] = "too many requests in progress"
        logger.log(
            level,
            "%s %s %s",
            request.method,
            request.url.path,
            response.status_code,
            extra={"fields": fields},
        )
    response.headers["X-Request-ID"] = trace_id
    trace_id_var.reset(token)
    return response


def _health() -> dict[str, str]:
    return {"status": "ok"}


def _metrics() -> Response:
    return Response(generate_latest(API_REGISTRY), media_type=CONTENT_TYPE_LATEST)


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
        app.state.in_flight = 0
        HTTP_IN_FLIGHT.set_function(lambda: app.state.in_flight)
        HTTP_IN_FLIGHT_LIMIT.set_function(lambda: config.max_in_flight_requests)
        DB_POOL_IN_USE.set_function(db.checked_out)
        DB_POOL_SIZE.set_function(lambda: db.pool_size)
        yield
        watcher.stop()
        fx_client.close()
        db.dispose()

    app = FastAPI(title="Financial Data API", lifespan=lifespan)
    app.include_router(api.router)
    app.include_router(admin_api.router)
    app.add_api_route("/health", _health)
    app.add_api_route("/metrics", _metrics, include_in_schema=False)
    app.middleware("http")(_observe)
    app.add_exception_handler(PoolTimeoutError, _pool_timeout)
    app.add_exception_handler(DBAPIError, _database_error)
    return app

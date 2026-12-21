"""FastAPI dependencies shared by the routers."""

import itertools
import secrets
from collections.abc import AsyncIterator, Iterator
from typing import Annotated, cast

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from demo_app.db import Database
from demo_app.fx import FxClient, RateCache
from demo_app.runtime_config import CONNECTION_REUSE_FLAG, RuntimeConfig
from demo_app.settings import Settings

# With the connection-reuse flag on, one request in this many keeps its connection for reuse.
REUSE_EVERY_N_REQUESTS = 20

_request_counter = itertools.count(1)


async def admit(request: Request) -> AsyncIterator[None]:
    """Shed load: past the runtime in-flight limit, answer 503 at once instead of queueing.

    Runs on the event loop, before the endpoint waits for a worker thread, so an overloaded API
    degrades into latency and errors rather than piling up requests whose clients have gone.
    """
    state = request.app.state
    if state.in_flight >= state.config.max_in_flight_requests:
        request.state.shed = True
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "service temporarily unavailable")
    state.in_flight += 1
    try:
        yield
    finally:
        state.in_flight -= 1


def get_db(request: Request) -> Database:
    return cast(Database, request.app.state.db)


def get_config(request: Request) -> RuntimeConfig:
    return cast(RuntimeConfig, request.app.state.config)


def get_fx_client(request: Request) -> FxClient:
    return cast(FxClient, request.app.state.fx_client)


def get_rate_cache(request: Request) -> RateCache:
    return cast(RateCache, request.app.state.rate_cache)


def get_session(
    db: Annotated[Database, Depends(get_db)], config: Annotated[RuntimeConfig, Depends(get_config)]
) -> Iterator[Session]:
    if config.flag(CONNECTION_REUSE_FLAG) and next(_request_counter) % REUSE_EVERY_N_REQUESTS == 0:
        db.hold_connection(lambda: config.flag(CONNECTION_REUSE_FLAG))
    with db.session() as session:
        yield session


def require_admin_key(
    request: Request, x_admin_key: Annotated[str | None, Header()] = None
) -> None:
    settings = cast(Settings, request.app.state.settings)
    expected = settings.demo_admin_api_key.get_secret_value()
    if not expected or x_admin_key is None or not secrets.compare_digest(x_admin_key, expected):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid admin key")


def get_actor(x_actor: Annotated[str, Header(max_length=64)] = "admin-api") -> str:
    return x_actor


SessionDep = Annotated[Session, Depends(get_session)]
DatabaseDep = Annotated[Database, Depends(get_db)]
ConfigDep = Annotated[RuntimeConfig, Depends(get_config)]
ActorDep = Annotated[str, Depends(get_actor)]
FxClientDep = Annotated[FxClient, Depends(get_fx_client)]
RateCacheDep = Annotated[RateCache, Depends(get_rate_cache)]

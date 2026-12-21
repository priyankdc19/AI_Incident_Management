"""Database access: a resizable request pool, a control pool for admin work, held connections."""

import threading
from collections.abc import Callable
from typing import cast

from sqlalchemy import URL, Connection, Engine, QueuePool, create_engine, text
from sqlalchemy.orm import Session

CONTROL_POOL_SIZE = 2


class Database:
    """Owns the engines. The request pool can be resized at runtime without a restart."""

    def __init__(
        self, url: URL, pool_size: int, pool_timeout: float, statement_timeout_ms: int
    ) -> None:
        self._url = url
        self._statement_timeout_ms = statement_timeout_ms
        self._lock = threading.Lock()
        self._held: list[Connection] = []
        self.pool_size = pool_size
        self.pool_timeout = pool_timeout
        self.engine = self._request_engine(pool_size, pool_timeout)
        # Admin and config work use their own pool, so they work even when the request pool is full.
        self.control_engine = create_engine(
            url,
            pool_size=CONTROL_POOL_SIZE,
            max_overflow=0,
            pool_pre_ping=True,
            connect_args=self._connect_args("demo-api-control"),
        )

    def _connect_args(self, application_name: str) -> dict[str, str]:
        return {
            "application_name": application_name,
            "options": f"-c statement_timeout={self._statement_timeout_ms}",
        }

    def _request_engine(self, pool_size: int, pool_timeout: float) -> Engine:
        return create_engine(
            self._url,
            pool_size=pool_size,
            max_overflow=0,
            pool_timeout=pool_timeout,
            pool_pre_ping=True,
            connect_args=self._connect_args("demo-api"),
        )

    def session(self) -> Session:
        return Session(self.engine)

    def resize(self, pool_size: int, pool_timeout: float) -> None:
        with self._lock:
            if (pool_size, pool_timeout) == (self.pool_size, self.pool_timeout):
                return
            old = self.engine
            self.engine = self._request_engine(pool_size, pool_timeout)
            self.pool_size, self.pool_timeout = pool_size, pool_timeout
        old.dispose()

    def hold_connection(self, still_wanted: Callable[[], bool] = lambda: True) -> None:
        """Keep a pooled connection open in a transaction for later reuse (connection reuse).

        Getting a connection can wait for the pool. If reuse was switched off meanwhile, the
        release has already run, so the connection is closed instead of held forever.
        """
        connection = self.engine.connect()
        connection.execute(text("SELECT 1"))
        with self._lock:
            if still_wanted():
                self._held.append(connection)
                return
        connection.close()

    def release_held(self) -> None:
        with self._lock:
            held, self._held = self._held, []
        for connection in held:
            connection.close()

    def checked_out(self) -> int:
        return cast(QueuePool, self.engine.pool).checkedout()

    def held_count(self) -> int:
        with self._lock:
            return len(self._held)

    def dispose(self) -> None:
        self.release_held()
        self.engine.dispose()
        self.control_engine.dispose()

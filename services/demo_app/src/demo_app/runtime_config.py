"""Live configuration: startup defaults overridden by `service_config` rows and `feature_flags`.

Changes made through the admin API apply immediately; a watcher thread picks up changes written to
the database directly within a few seconds.
"""

import logging
import threading

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from demo_app.db import Database
from demo_app.models import FeatureFlag, ServiceConfig
from demo_app.settings import Settings

logger = logging.getLogger(__name__)

POOL_SIZE_KEY = "db_pool_size"
POOL_TIMEOUT_KEY = "db_pool_timeout"
WORKER_CONCURRENCY_KEY = "worker_concurrency"
CONCURRENCY_LIMIT_KEY = "max_in_flight_requests"
CONNECTION_REUSE_FLAG = "conn_reuse_v2"
FX_CACHED_RATES_FLAG = "fx_cached_rates"
FX_ROUNDING_V2_FLAG = "fx_rounding_v2"


class RuntimeConfig:
    def __init__(self, settings: Settings, db: Database) -> None:
        self._settings = settings
        self._db = db
        self._lock = threading.Lock()
        self._values: dict[str, str] = {}
        self._flags: dict[str, bool] = {}

    def refresh(self) -> None:
        with self._db.control_engine.connect() as conn:
            values = dict(conn.execute(select(ServiceConfig.key, ServiceConfig.value)).all())
            flags = dict(conn.execute(select(FeatureFlag.name, FeatureFlag.enabled)).all())
        with self._lock:
            reuse_switched_off = self._flags.get(CONNECTION_REUSE_FLAG, False) and not flags.get(
                CONNECTION_REUSE_FLAG, False
            )
            self._values, self._flags = values, flags
        if reuse_switched_off:
            self._db.release_held()
        self._db.resize(self.db_pool_size, self.db_pool_timeout)

    def _value(self, key: str) -> str | None:
        with self._lock:
            return self._values.get(key)

    @property
    def db_pool_size(self) -> int:
        value = self._value(POOL_SIZE_KEY)
        return int(value) if value is not None else self._settings.db_pool_size

    @property
    def db_pool_timeout(self) -> float:
        value = self._value(POOL_TIMEOUT_KEY)
        return float(value) if value is not None else self._settings.db_pool_timeout

    @property
    def max_in_flight_requests(self) -> int:
        value = self._value(CONCURRENCY_LIMIT_KEY)
        return int(value) if value is not None else self._settings.max_in_flight_requests

    @property
    def worker_concurrency(self) -> int:
        value = self._value(WORKER_CONCURRENCY_KEY)
        return int(value) if value is not None else self._settings.worker_concurrency

    def flag(self, name: str) -> bool:
        with self._lock:
            return self._flags.get(name, False)

    def flags(self) -> dict[str, bool]:
        with self._lock:
            return dict(self._flags)


class ConfigWatcher:
    """Background thread that refreshes the runtime config on an interval."""

    def __init__(self, config: RuntimeConfig, interval_seconds: float) -> None:
        self._config = config
        self._interval = interval_seconds
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="config-watcher", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=self._interval + 5)

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                self._config.refresh()
            except SQLAlchemyError:
                logger.warning("runtime config refresh failed", exc_info=True)

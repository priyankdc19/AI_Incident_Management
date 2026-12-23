"""The data-source interface every read tool goes through.

The shapes match what a Phase 3 bundle stores (docs/DATASETS.md 3), so the live source and the
replay source give a tool the same input for the same moment, and the tool computes the same output.
"""

from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any, Literal, Protocol

from pydantic import BaseModel

# The windows a bundle records; live reads the same windows ending at "now".
METRICS_WINDOW = timedelta(minutes=30)
METRICS_STEP_S = 15
LOGS_WINDOW = timedelta(minutes=30)
CHANGES_WINDOW = timedelta(hours=2)


class SourceUnavailableError(Exception):
    """A backing system (admin API, Prometheus, Loki, database) did not answer."""


class Series(BaseModel):
    labels: dict[str, str]
    points: list[tuple[float, float]]


class LogRow(BaseModel):
    ts: datetime
    service: str
    level: str
    line: str


class Change(BaseModel):
    occurred_at: datetime
    kind: str
    description: str
    actor: str


class ConfigSnapshot(BaseModel):
    """`config.json`: the admin API's answer, or why there was none."""

    ok: bool
    config: dict[str, Any] | None = None
    error: str | None = None


class DbSession(BaseModel):
    pid: int
    user: str | None
    application_name: str | None
    state: str | None
    wait_event_type: str | None
    wait_event: str | None
    transaction_age_s: float | None
    query_age_s: float | None
    query: str | None
    blocked_by: list[int]


class TableStats(BaseModel):
    table: str
    seq_scan: int | None
    idx_scan: int | None
    live_rows: int | None


class DbSample(BaseModel):
    ts: datetime
    sessions: list[DbSession]
    tables: list[TableStats]


class Source(Protocol):
    mode: Literal["live", "replay"]

    def now(self) -> datetime:
        """The moment tools answer for: the wall clock (live) or the bundle's observed_at."""
        ...

    def metric(self, query_id: str) -> list[Series]:
        """A recorded query over the metrics window ending at now()."""
        ...

    def alerts(self) -> list[dict[str, Any]]:
        """Prometheus's alert list (pending and firing) at now()."""
        ...

    def logs(
        self,
        start: datetime,
        service: str | None = None,
        levels: frozenset[str] | None = None,
        contains: str | None = None,
    ) -> Iterator[LogRow]:
        """Log rows from start to now(), oldest first; exact filters (substring for contains)."""
        ...

    def changes(self) -> list[Change]:
        """Change events in the changes window ending at now(), oldest first."""
        ...

    def config(self) -> ConfigSnapshot: ...

    def db_sample(self) -> DbSample:
        """The latest database activity sample at or before now()."""
        ...

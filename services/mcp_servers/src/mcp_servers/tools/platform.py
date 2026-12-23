"""Platform tools (read only): change history, current configuration and database activity."""

from collections import Counter
from datetime import datetime, timedelta

from pydantic import BaseModel

from mcp_servers.models import ErrorCode, Observed, ToolFailureError, Untrusted, untrusted
from mcp_servers.sources import DbSession, Source, TableStats

QUERY_LIMIT = 200


class ChangeEvent(BaseModel):
    occurred_at: datetime
    kind: str
    actor: Untrusted
    description: Untrusted


class RecentChanges(Observed):
    hours: int
    changes: list[ChangeEvent]


def recent_changes(source: Source, hours: int, kind: str | None) -> RecentChanges:
    """Deployments, config and flag changes, scaling and maintenance, newest first."""
    if not 1 <= hours <= 2:
        raise ToolFailureError(ErrorCode.INVALID_INPUT, "hours must be 1 or 2")
    now = source.now()
    start = now - timedelta(hours=hours)
    changes = [
        ChangeEvent(
            occurred_at=c.occurred_at,
            kind=c.kind,
            actor=untrusted(c.actor),
            description=untrusted(c.description),
        )
        for c in reversed(source.changes())
        if c.occurred_at > start and (kind is None or c.kind == kind)
    ]
    return RecentChanges(source=source.mode, observed_at=now, hours=hours, changes=changes)


class FeatureFlag(BaseModel):
    name: Untrusted
    enabled: bool


class WorkerSetting(BaseModel):
    name: Untrusted
    value: Untrusted


class ServiceConfig(Observed):
    db_pool_size: int
    db_pool_timeout_seconds: float
    max_in_flight_requests: int
    worker_concurrency: int
    feature_flags: list[FeatureFlag]
    worker_config_version: int
    worker_config_known_good: bool
    worker_config: list[WorkerSetting]


def service_config(source: Source) -> ServiceConfig:
    """Pool, concurrency, feature flags and the worker's active configuration version."""
    config = source.config().config or {}
    worker = config["worker_config"]
    return ServiceConfig(
        source=source.mode,
        observed_at=source.now(),
        db_pool_size=config["db_pool_size"],
        db_pool_timeout_seconds=config["db_pool_timeout_seconds"],
        max_in_flight_requests=config["max_in_flight_requests"],
        worker_concurrency=config["worker_concurrency"],
        feature_flags=[
            FeatureFlag(name=untrusted(name), enabled=enabled)
            for name, enabled in sorted(config["feature_flags"].items())
        ],
        worker_config_version=worker["version"],
        worker_config_known_good=worker["known_good"],
        worker_config=[
            WorkerSetting(name=untrusted(name), value=untrusted(str(value)))
            for name, value in sorted(worker["config"].items())
        ],
    )


class ConnectionCount(BaseModel):
    application: str
    state: str
    count: int


class WaitEvent(BaseModel):
    wait_event_type: str
    wait_event: str
    count: int


class SessionDetail(BaseModel):
    pid: int
    application: str
    state: str
    transaction_age_s: float | None
    query_age_s: float | None
    blocked_by: list[int]
    query: Untrusted


class DbActivity(Observed):
    sampled_at: datetime
    connections: list[ConnectionCount]
    wait_events: list[WaitEvent]
    blocked_sessions: list[SessionDetail]
    longest_transactions: list[SessionDetail]
    tables: list[TableStats]


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 3)


def _detail(s: DbSession) -> SessionDetail:
    return SessionDetail(
        pid=s.pid,
        application=s.application_name or "",
        state=s.state or "",
        transaction_age_s=_round(s.transaction_age_s),
        query_age_s=_round(s.query_age_s),
        blocked_by=s.blocked_by,
        query=untrusted((s.query or "")[:QUERY_LIMIT]),
    )


def db_activity(source: Source) -> DbActivity:
    """Connections by application and state, wait events, sessions waiting on locks (with what
    blocks them) and the longest open transactions, from the latest activity sample."""
    sample = source.db_sample()
    states = Counter((s.application_name or "", s.state or "") for s in sample.sessions)
    waits = Counter(
        (s.wait_event_type, s.wait_event)
        for s in sample.sessions
        if s.wait_event_type and s.wait_event and s.state != "idle"
    )
    in_transaction = [s for s in sample.sessions if s.transaction_age_s is not None]
    in_transaction.sort(key=lambda s: -(s.transaction_age_s or 0))
    return DbActivity(
        source=source.mode,
        observed_at=source.now(),
        sampled_at=sample.ts,
        connections=[
            ConnectionCount(application=app, state=state, count=n)
            for (app, state), n in sorted(states.items())
        ],
        wait_events=[
            WaitEvent(wait_event_type=t, wait_event=e, count=n) for (t, e), n in waits.most_common()
        ],
        blocked_sessions=[_detail(s) for s in sample.sessions if s.blocked_by],
        longest_transactions=[_detail(s) for s in in_transaction[:5]],
        tables=sample.tables,
    )

"""Live: answers from the running stack, read only.

Prometheus and Loki over HTTP, the demo database through IncidentPilot's read-only role, and the
demo admin API's GET /admin/config. Window lengths and query text are the ones a bundle records.
"""

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any, Literal

import httpx
import psycopg
from incident_catalog.queries import QUERIES
from psycopg.rows import dict_row

from mcp_servers.settings import Settings
from mcp_servers.sources.base import (
    CHANGES_WINDOW,
    METRICS_STEP_S,
    METRICS_WINDOW,
    Change,
    ConfigSnapshot,
    DbSample,
    LogRow,
    Series,
    SourceUnavailableError,
)

LOG_PAGE = 5000  # Loki's default max_entries_limit_per_query

SESSIONS_SQL = """
SELECT pid, usename AS user, application_name, state, wait_event_type, wait_event,
       extract(epoch FROM now() - xact_start)::float8 AS transaction_age_s,
       extract(epoch FROM now() - query_start)::float8 AS query_age_s,
       left(query, 200) AS query, pg_blocking_pids(pid) AS blocked_by
FROM pg_stat_activity
WHERE datname = 'demo_app' AND pid <> pg_backend_pid() AND backend_type = 'client backend'
ORDER BY pid
"""
TABLES_SQL = """
SELECT relname AS table, seq_scan, idx_scan, n_live_tup AS live_rows
FROM pg_stat_user_tables ORDER BY relname
"""
CHANGES_SQL = """
SELECT occurred_at, kind, description, actor FROM change_events
WHERE occurred_at > %s AND occurred_at <= %s ORDER BY occurred_at
"""


class LiveSource:
    mode: Literal["live", "replay"] = "live"

    def __init__(self, settings: Settings, at: datetime | None = None) -> None:
        """`at` pins "now" to a past moment (the live-versus-replay test), else the wall clock."""
        self._at = at
        timeout = settings.source_timeout_s
        self._prometheus = httpx.Client(base_url=settings.prometheus_url, timeout=timeout)
        self._loki = httpx.Client(base_url=settings.loki_url, timeout=timeout)
        self._admin = httpx.Client(
            base_url=settings.demo_admin_url,
            headers={
                "X-Admin-Key": settings.demo_admin_api_key.get_secret_value(),
                "X-Actor": "incidentpilot-platform",
            },
            timeout=timeout,
        )
        self._conninfo = psycopg.conninfo.make_conninfo(
            host=settings.postgres_host,
            port=settings.postgres_port,
            dbname=settings.demo_db_name,
            user=settings.incidentpilot_db_user,
            password=settings.incidentpilot_db_password.get_secret_value(),
            application_name="incidentpilot-platform",
            connect_timeout=int(timeout),
        )

    def now(self) -> datetime:
        return self._at or datetime.now(UTC)

    def _get(self, client: httpx.Client, path: str, params: dict[str, Any]) -> Any:
        try:
            return client.get(path, params=params).raise_for_status().json()["data"]
        except httpx.HTTPError as exc:
            raise SourceUnavailableError(f"{client.base_url.host} did not answer") from exc

    def metric(self, query_id: str) -> list[Series]:
        end = self.now()
        params = {
            "query": QUERIES[query_id],
            "start": (end - METRICS_WINDOW).timestamp(),
            "end": end.timestamp(),
            "step": METRICS_STEP_S,
        }
        result = self._get(self._prometheus, "/api/v1/query_range", params)["result"]
        return [
            Series(labels=item["metric"], points=[(float(t), float(v)) for t, v in item["values"]])
            for item in result
        ]

    def alerts(self) -> list[dict[str, Any]]:
        return list(self._get(self._prometheus, "/api/v1/alerts", {})["alerts"])

    def logs(
        self,
        start: datetime,
        service: str | None = None,
        levels: frozenset[str] | None = None,
        contains: str | None = None,
    ) -> Iterator[LogRow]:
        """Pages forward through Loki; a page starts at the last timestamp read, so lines at that
        timestamp come again and are skipped (the Phase 3 recorder does the same)."""
        selector = [f'service="{service}"' if service else 'service=~"demo-api|demo-worker"']
        if levels:
            selector.append(f'level=~"{"|".join(sorted(levels))}"')
        query = "{" + ", ".join(selector) + "}" + (f" |= `{contains}`" if contains else "")
        start_ns = int(start.timestamp() * 1e9)
        end_ns = int(self.now().timestamp() * 1e9)
        boundary: set[tuple[int, str, str]] = set()
        while True:
            params = {
                "query": query,
                "start": start_ns,
                "end": end_ns,
                "limit": LOG_PAGE,
                "direction": "forward",
            }
            data = self._get(self._loki, "/loki/api/v1/query_range", params)
            page = sorted(
                (int(ts), json.dumps(stream["stream"], sort_keys=True), line)
                for stream in data["result"]
                for ts, line in stream["values"]
            )
            for key in page:
                if key in boundary:
                    continue
                ts, labels, line = key
                stream = json.loads(labels)
                yield LogRow(
                    ts=datetime.fromtimestamp(ts / 1e9, UTC),
                    service=stream.get("service", ""),
                    level=stream.get("level", ""),
                    line=line,
                )
            if len(page) < LOG_PAGE:
                return
            start_ns = page[-1][0]
            boundary = {key for key in page if key[0] == start_ns}

    def _query(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        try:
            with psycopg.connect(self._conninfo, row_factory=dict_row) as conn:
                return conn.execute(sql, params).fetchall()
        except psycopg.OperationalError as exc:
            raise SourceUnavailableError("the demo database did not answer") from exc

    def changes(self) -> list[Change]:
        end = self.now()
        rows = self._query(CHANGES_SQL, (end - CHANGES_WINDOW, end))
        return [Change.model_validate(row) for row in rows]

    def config(self) -> ConfigSnapshot:
        try:
            response = self._admin.get("/admin/config").raise_for_status()
        except httpx.HTTPError as exc:
            raise SourceUnavailableError("the demo admin API did not answer") from exc
        return ConfigSnapshot(ok=True, config=response.json())

    def db_sample(self) -> DbSample:
        taken = datetime.now(UTC)
        sessions = self._query(SESSIONS_SQL)
        tables = self._query(TABLES_SQL)
        return DbSample.model_validate({"ts": taken, "sessions": sessions, "tables": tables})

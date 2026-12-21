"""Reads every data source a bundle holds, as of a given moment, from the running stack.

Each read takes the moment it is "as of", so nothing after `observed_at` enters a bundle. Keys come
from the repo's `.env` file by name; nothing here prints one.
"""

import gzip
import json
import threading
import time
from collections import deque
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import psycopg
from incident_catalog.queries import QUERIES
from psycopg.rows import dict_row

CONTROLLER_URL = "http://127.0.0.1:8002"
DEMO_API_URL = "http://127.0.0.1:8001"
PROMETHEUS_URL = "http://127.0.0.1:9090"
LOKI_URL = "http://127.0.0.1:3100"
RECORDER_ACTOR = "campaign-recorder"

METRICS_WINDOW = timedelta(minutes=30)
METRICS_STEP_S = 15
LOGS_WINDOW = timedelta(minutes=30)
LOG_PAGE = 5000  # Loki's default max_entries_limit_per_query
CHANGES_WINDOW = timedelta(hours=2)
DB_WINDOW = timedelta(minutes=10)
DB_SAMPLE_S = 10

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
INDEXES_SQL = """
SELECT tablename AS table, indexname AS index, indexdef AS definition
FROM pg_indexes WHERE schemaname = 'public' ORDER BY tablename, indexname
"""
CHANGES_SQL = """
SELECT occurred_at, kind, description, actor FROM change_events
WHERE occurred_at > %s AND occurred_at <= %s ORDER BY occurred_at
"""


def read_env(path: Path) -> dict[str, str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    pairs = (line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))
    return {key.strip(): value.strip() for key, value in pairs}


def iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def db_conninfo(env: dict[str, str]) -> str:
    return psycopg.conninfo.make_conninfo(
        host="127.0.0.1",
        port=env.get("POSTGRES_PORT", "5432"),
        dbname="demo_app",
        user=env["POSTGRES_USER"],
        password=env["POSTGRES_PASSWORD"],
        application_name=RECORDER_ACTOR,
    )


def _json_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {key: iso(value) if isinstance(value, datetime) else value for key, value in row.items()}
        for row in rows
    ]


class _RetryReads(httpx.HTTPTransport):
    """Retries a GET once when the server drops the connection.

    Docker Desktop's port forwarding now and then closes a kept-alive connection; the pilot lost
    two runs to it before any fault was injected. Writes are never retried.
    """

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        try:
            return super().handle_request(request)
        except httpx.RemoteProtocolError:
            if request.method != "GET":
                raise
            return super().handle_request(request)


class Stack:
    """The fault controller, the demo admin API, Prometheus, Loki and the demo database."""

    def __init__(self, env: dict[str, str]) -> None:
        self._conninfo = db_conninfo(env)
        self.controller = httpx.Client(
            base_url=CONTROLLER_URL,
            headers={"X-API-Key": env["FAULT_CONTROLLER_API_KEY"]},
            timeout=120,
            transport=_RetryReads(),
        )
        self._admin = httpx.Client(
            base_url=DEMO_API_URL,
            headers={"X-Admin-Key": env["DEMO_ADMIN_API_KEY"], "X-Actor": RECORDER_ACTOR},
            timeout=10,
            transport=_RetryReads(),
        )
        self._prometheus = httpx.Client(
            base_url=PROMETHEUS_URL, timeout=30, transport=_RetryReads()
        )
        self._loki = httpx.Client(base_url=LOKI_URL, timeout=30, transport=_RetryReads())

    # Fault controller

    def inject(self, fault: str, seed: int) -> dict[str, Any]:
        response = self.controller.post(f"/faults/{fault}/inject", json={"seed": seed})
        return dict(response.raise_for_status().json())

    def revert(self, run_id: str) -> dict[str, Any]:
        response = self.controller.post(f"/faults/{run_id}/revert")
        return dict(response.raise_for_status().json())

    def active_runs(self) -> list[dict[str, Any]]:
        return list(self.controller.get("/faults/active").raise_for_status().json())

    def restart_noise(self, seed: int) -> None:
        self.controller.post("/noise/stop").raise_for_status()
        self.controller.post("/noise/start", json={"seed": seed}).raise_for_status()

    def stop_noise(self) -> None:
        self.controller.post("/noise/stop").raise_for_status()

    # Instant sources (read at observed_at)

    def alerts(self) -> list[dict[str, Any]]:
        data = self._prometheus.get("/api/v1/alerts").raise_for_status().json()
        return list(data["data"]["alerts"])

    def config(self) -> dict[str, Any]:
        """What the platform tool would return, including the error when the API is down."""
        try:
            response = self._admin.get("/admin/config")
        except httpx.HTTPError as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        if response.is_error:
            return {"ok": False, "error": f"HTTP {response.status_code}", "body": response.text}
        return {"ok": True, "config": response.json()}

    def db_schema(self) -> list[dict[str, Any]]:
        with psycopg.connect(self._conninfo, row_factory=dict_row) as conn:
            return conn.execute(INDEXES_SQL).fetchall()

    # Range sources (read shortly after observed_at, ending at it)

    def metrics(self, end: datetime) -> dict[str, Any]:
        start = end - METRICS_WINDOW
        results = {}
        for query_id, expr in QUERIES.items():
            params: dict[str, str | float] = {
                "query": expr,
                "start": start.timestamp(),
                "end": end.timestamp(),
                "step": METRICS_STEP_S,
            }
            data = self._prometheus.get("/api/v1/query_range", params=params)
            results[query_id] = {"expr": expr, "result": data.raise_for_status().json()["data"]}
        return {"start": iso(start), "end": iso(end), "step_s": METRICS_STEP_S, "queries": results}

    def scrape_times(self, end: datetime, window: timedelta) -> list[float]:
        """Raw sample times of Prometheus scraping itself: a gap means the machine stalled."""
        query = f'up{{job="prometheus"}}[{int(window.total_seconds())}s]'
        data = self._prometheus.get(
            "/api/v1/query", params={"query": query, "time": end.timestamp()}
        )
        result = data.raise_for_status().json()["data"]["result"]
        return [float(ts) for ts, _ in result[0]["values"]] if result else []

    def write_logs(self, end: datetime, path: Path) -> int:
        """Write every log line of the window to a gzip JSONL file, oldest first; return the count.

        Loki returns at most LOG_PAGE lines per query, so this pages forward from the window
        start and writes each page as it arrives: a full window is about 150k lines, too many to
        hold in memory on this laptop. A page starts at the last timestamp already read (start is
        inclusive), so lines at that timestamp come again and are skipped.
        """
        start_ns = int((end - LOGS_WINDOW).timestamp() * 1e9)
        end_ns = int(end.timestamp() * 1e9)
        boundary: set[tuple[int, str, str]] = set()
        count = 0
        with gzip.open(path, "wt", encoding="utf-8", newline="\n") as file:
            while True:
                params: dict[str, str | int] = {
                    "query": '{service=~"demo-api|demo-worker"}',
                    "start": start_ns,
                    "end": end_ns,
                    "limit": LOG_PAGE,
                    "direction": "forward",
                }
                data = self._loki.get("/loki/api/v1/query_range", params=params)
                page = sorted(
                    (int(ts), json.dumps(stream["stream"], sort_keys=True), line)
                    for stream in data.raise_for_status().json()["data"]["result"]
                    for ts, line in stream["values"]
                )
                for key in page:
                    if key in boundary:
                        continue
                    ts, labels, line = key
                    stream = json.loads(labels)
                    row = {
                        "ts": iso(datetime.fromtimestamp(ts / 1e9, UTC)),
                        "service": stream.get("service"),
                        "level": stream.get("level"),
                        "line": line,
                    }
                    file.write(json.dumps(row) + "\n")
                    count += 1
                if len(page) < LOG_PAGE:
                    return count
                start_ns = page[-1][0]
                boundary = {key for key in page if key[0] == start_ns}

    def changes(self, end: datetime) -> list[dict[str, Any]]:
        with psycopg.connect(self._conninfo, row_factory=dict_row) as conn:
            rows = conn.execute(CHANGES_SQL, (end - CHANGES_WINDOW, end)).fetchall()
        return _json_rows(rows)


class DbSampler:
    """Samples database activity every DB_SAMPLE_S seconds in the background.

    Postgres keeps no history of sessions, so the samples a bundle needs must be taken while the run
    happens. Only the demo database is sampled, and the sampler's own session is left out.
    """

    def __init__(self, conninfo: str, keep: timedelta = timedelta(minutes=20)) -> None:
        self._conninfo = conninfo
        self._samples: deque[tuple[datetime, dict[str, Any]]] = deque(
            maxlen=int(keep.total_seconds()) // DB_SAMPLE_S
        )
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="db-sampler", daemon=True)
        self.started_at = datetime.now(UTC)
        self.errors = 0

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=30)

    def window(self, end: datetime, length: timedelta = DB_WINDOW) -> list[dict[str, Any]]:
        start = end - length
        with self._lock:
            return [sample for taken, sample in self._samples if start < taken <= end]

    def _run(self) -> None:
        conn: psycopg.Connection[dict[str, Any]] | None = None
        while not self._stop.is_set():
            started = time.monotonic()
            try:
                if conn is None or conn.closed:
                    conn = psycopg.connect(self._conninfo, row_factory=dict_row, autocommit=True)
                taken = datetime.now(UTC)
                sample = self._sample(conn, taken)
                with self._lock:
                    self._samples.append((taken, sample))
            except psycopg.Error:
                self.errors += 1
                conn = None
            self._stop.wait(max(0.0, DB_SAMPLE_S - (time.monotonic() - started)))
        if conn is not None:
            conn.close()

    @staticmethod
    def _sample(conn: psycopg.Connection[dict[str, Any]], taken: datetime) -> dict[str, Any]:
        sessions = conn.execute(SESSIONS_SQL).fetchall()
        tables = conn.execute(TABLES_SQL).fetchall()
        return {"ts": iso(taken), "sessions": _json_rows(sessions), "tables": tables}

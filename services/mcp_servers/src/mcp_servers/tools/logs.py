"""Logs tools: search log lines and group warnings and errors into patterns."""

import json
import re
from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel

from mcp_servers.models import ErrorCode, Observed, ToolFailureError, Untrusted, untrusted
from mcp_servers.sources import LogRow, Source
from mcp_servers.sources.base import LOGS_WINDOW

Service = Literal["demo-api", "demo-worker"]
Level = Literal["info", "warning", "error"]
LINE_LIMIT = 500
SEARCH_TEXT = re.compile(r"^[^`\n\r]{2,100}$")
IDS = re.compile(r"\b[0-9a-f]{8,}\b|\b[0-9a-f]{8}-[0-9a-f-]{27}\b")
PATH_IDS = re.compile(r"/\d+")
# decimals and long numbers (durations, counters); short integers such as status codes stay
NUMBERS = re.compile(r"\b\d+\.\d+\b|\b\d{5,}\b")


def _minutes(minutes: int) -> timedelta:
    if not 1 <= minutes <= 30:
        raise ToolFailureError(ErrorCode.INVALID_INPUT, "minutes must be between 1 and 30")
    return timedelta(minutes=minutes)


def _message(row: LogRow) -> str:
    try:
        parsed = json.loads(row.line)
    except json.JSONDecodeError:
        return row.line
    return str(parsed.get("message", row.line)) if isinstance(parsed, dict) else row.line


class LogEntry(BaseModel):
    ts: datetime
    service: str
    level: str
    line: Untrusted


class LogSearch(Observed):
    matched: int
    entries: list[LogEntry]


def search_logs(
    source: Source,
    service: Service | None,
    level: Level | None,
    contains: str | None,
    minutes: int,
    limit: int,
) -> LogSearch:
    """The newest matching lines first; `matched` counts all of them."""
    if contains is not None and not SEARCH_TEXT.match(contains):
        raise ToolFailureError(
            ErrorCode.INVALID_INPUT, "contains must be 2-100 characters, one line, no backticks"
        )
    if not 1 <= limit <= 50:
        raise ToolFailureError(ErrorCode.INVALID_INPUT, "limit must be between 1 and 50")
    now = source.now()
    levels = frozenset({level}) if level else None
    rows = list(source.logs(now - _minutes(minutes), service, levels, contains))
    entries = [
        LogEntry(ts=r.ts, service=r.service, level=r.level, line=untrusted(r.line[:LINE_LIMIT]))
        for r in reversed(rows[-limit:])
    ]
    return LogSearch(source=source.mode, observed_at=now, matched=len(rows), entries=entries)


class ErrorPattern(BaseModel):
    service: str
    level: str
    pattern: Untrusted
    count: int
    count_before: int
    first_seen: datetime
    last_seen: datetime


class ErrorPatterns(Observed):
    minutes: int
    patterns: list[ErrorPattern]


def _pattern(message: str) -> str:
    masked = PATH_IDS.sub("/<n>", IDS.sub("<id>", message))
    return NUMBERS.sub("<n>", masked)[:LINE_LIMIT]


def error_patterns(source: Source, service: Service | None, minutes: int) -> ErrorPatterns:
    """Warnings and errors in the last `minutes`, grouped by message (ids, path ids and long or
    decimal numbers masked), with the count in the same length of time just before (within the
    recorded 30 minutes), so new patterns stand out."""
    now = source.now()
    span = _minutes(minutes)
    start = now - span
    grouped: dict[tuple[str, str, str], list[datetime]] = {}
    before: dict[tuple[str, str, str], int] = {}
    lookback = max(start - span, now - LOGS_WINDOW)
    for row in source.logs(lookback, service, frozenset({"warning", "error"})):
        key = (row.service, row.level, _pattern(_message(row)))
        if row.ts >= start:
            grouped.setdefault(key, []).append(row.ts)
        else:
            before[key] = before.get(key, 0) + 1
    patterns = [
        ErrorPattern(
            service=key[0],
            level=key[1],
            pattern=untrusted(key[2]),
            count=len(times),
            count_before=before.get(key, 0),
            first_seen=min(times),
            last_seen=max(times),
        )
        for key, times in grouped.items()
    ]
    patterns.sort(key=lambda p: (-p.count, p.service, p.pattern.untrusted_text))
    return ErrorPatterns(
        source=source.mode, observed_at=now, minutes=minutes, patterns=patterns[:15]
    )

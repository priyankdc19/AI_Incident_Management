"""Summaries of a metric series over the recorded window."""

import math
import statistics
from datetime import datetime

from pydantic import BaseModel

from mcp_servers.sources import Series

RECENT_S = 600  # "the last 10 minutes"


class Summary(BaseModel):
    """latest: the newest value; min/max over the last 10 minutes; median over the whole window."""

    latest: float | None
    min_10m: float | None
    max_10m: float | None
    median_30m: float | None


def _round(value: float) -> float:
    return float(f"{value:.4g}")


def finite(series: Series) -> list[tuple[float, float]]:
    return [(t, v) for t, v in series.points if math.isfinite(v)]


def summarise(series: Series | None, now: datetime) -> Summary:
    points = finite(series) if series else []
    recent = [v for t, v in points if t >= now.timestamp() - RECENT_S]
    return Summary(
        latest=_round(points[-1][1]) if points else None,
        min_10m=_round(min(recent)) if recent else None,
        max_10m=_round(max(recent)) if recent else None,
        median_30m=_round(statistics.median(v for _, v in points)) if points else None,
    )


def combine(series: list[Series]) -> Series:
    """Sum several series point by point (for example request rates of all statuses)."""
    totals: dict[float, float] = {}
    for item in series:
        for t, v in finite(item):
            totals[t] = totals.get(t, 0.0) + v
    return Series(labels={}, points=sorted(totals.items()))

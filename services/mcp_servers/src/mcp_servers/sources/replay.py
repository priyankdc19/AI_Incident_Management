"""Replay: answers from one recorded Phase 3 bundle, as of its observed_at.

It reads only the bundle directory (never labels), and is always named and logged as `replay`.
"""

import gzip
import json
from collections.abc import Iterator
from datetime import datetime
from functools import cached_property
from pathlib import Path
from typing import Any, Literal

from mcp_servers.sources.base import (
    CHANGES_WINDOW,
    Change,
    ConfigSnapshot,
    DbSample,
    LogRow,
    Series,
    SourceUnavailableError,
)


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


class ReplaySource:
    mode: Literal["live", "replay"] = "replay"

    def __init__(self, bundle_dir: Path) -> None:
        self.bundle_dir = bundle_dir
        meta = _read(bundle_dir / "bundle.json")
        self._now = datetime.fromisoformat(meta["observed_at"])

    def now(self) -> datetime:
        return self._now

    @cached_property
    def _metrics(self) -> dict[str, Any]:
        return dict(_read(self.bundle_dir / "metrics.json")["queries"])

    def metric(self, query_id: str) -> list[Series]:
        result = self._metrics[query_id]["result"]["result"]
        return [
            Series(labels=item["metric"], points=[(float(t), float(v)) for t, v in item["values"]])
            for item in result
        ]

    def alerts(self) -> list[dict[str, Any]]:
        return list(_read(self.bundle_dir / "alerts_state.json"))

    def logs(
        self,
        start: datetime,
        service: str | None = None,
        levels: frozenset[str] | None = None,
        contains: str | None = None,
    ) -> Iterator[LogRow]:
        with gzip.open(self.bundle_dir / "logs.jsonl.gz", "rt", encoding="utf-8") as rows:
            for raw in rows:
                row = LogRow.model_validate_json(raw)
                if (
                    start <= row.ts <= self._now
                    and (service is None or row.service == service)
                    and (levels is None or row.level in levels)
                    and (contains is None or contains in row.line)
                ):
                    yield row

    def changes(self) -> list[Change]:
        changes = [Change.model_validate(c) for c in _read(self.bundle_dir / "changes.json")]
        start = self._now - CHANGES_WINDOW
        return [c for c in changes if start < c.occurred_at <= self._now]

    def config(self) -> ConfigSnapshot:
        snapshot = ConfigSnapshot.model_validate(_read(self.bundle_dir / "config.json"))
        if not snapshot.ok:
            raise SourceUnavailableError("the demo admin API did not answer")
        return snapshot

    def db_sample(self) -> DbSample:
        lines = (self.bundle_dir / "db_activity.jsonl").read_text(encoding="utf-8").splitlines()
        samples = [DbSample.model_validate_json(line) for line in lines if line]
        return max((s for s in samples if s.ts <= self._now), key=lambda s: s.ts)

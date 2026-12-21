"""Receives Alertmanager's webhook during a campaign, in place of IncidentPilot's `POST /alerts`.

Alertmanager posts to ALERT_WEBHOOK_URL (default `http://host.docker.internal:8000/alerts`), so the
recorder sees the same payload, at the same moment, that IncidentPilot will.
"""

import json
import queue
import re
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


@dataclass(frozen=True)
class Received:
    at: datetime
    payload: dict[str, Any]


class WebhookReceiver:
    def __init__(self, host: str = "127.0.0.1", port: int = 8000) -> None:
        self.received: queue.Queue[Received] = queue.Queue()
        inbox = self.received

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                inbox.put(Received(datetime.now(UTC), json.loads(body)))
                self.send_response(200)
                self.end_headers()

            def log_message(self, format: str, *args: Any) -> None:
                pass

        self._server = ThreadingHTTPServer((host, port), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def drain(self) -> None:
        while not self.received.empty():
            self.received.get_nowait()

    def next_firing(self, since: datetime, timeout_s: float) -> Received | None:
        """The first firing notification about an alert that started after `since`."""
        deadline = datetime.now(UTC).timestamp() + timeout_s
        while (left := deadline - datetime.now(UTC).timestamp()) > 0:
            try:
                item = self.received.get(timeout=left)
            except queue.Empty:
                return None
            if is_new_firing(item.payload, since):
                return item
        return None


def is_new_firing(payload: dict[str, Any], since: datetime) -> bool:
    return payload.get("status") == "firing" and any(
        alert.get("status") == "firing" and parse_time(alert["startsAt"]) >= since
        for alert in payload.get("alerts", [])
    )


def parse_time(value: str) -> datetime:
    """Alertmanager times carry nanoseconds; Python reads at most microseconds."""
    return datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", value))


def alert_name(payload: dict[str, Any]) -> str:
    return str(payload["alerts"][0]["labels"]["alertname"])

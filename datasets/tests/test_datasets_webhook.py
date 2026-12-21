import socket
from datetime import UTC, datetime, timedelta

import httpx
from incident_datasets.webhook import WebhookReceiver, alert_name, is_new_firing, parse_time

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)


def _payload(status: str, starts_at: str) -> dict[str, object]:
    alert = {"status": status, "startsAt": starts_at, "labels": {"alertname": "ApiHighErrorRate"}}
    return {"status": status, "alerts": [alert]}


def test_parse_time_reads_nanoseconds() -> None:
    assert parse_time("2026-12-19T12:00:01.123456789Z") == NOW + timedelta(
        seconds=1, microseconds=123456
    )


def test_only_new_firing_alerts_count() -> None:
    assert is_new_firing(_payload("firing", "2026-12-19T12:01:00Z"), NOW)
    assert not is_new_firing(_payload("resolved", "2026-12-19T12:01:00Z"), NOW)
    assert not is_new_firing(_payload("firing", "2026-12-19T11:50:00Z"), NOW)


def test_receiver_returns_the_first_new_firing_payload() -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    receiver = WebhookReceiver(host="127.0.0.1", port=port)
    receiver.start()
    try:
        url = f"http://127.0.0.1:{port}/alerts"
        httpx.post(url, json=_payload("resolved", "2026-12-19T12:01:00Z")).raise_for_status()
        httpx.post(url, json=_payload("firing", "2026-12-19T12:01:00Z")).raise_for_status()
        received = receiver.next_firing(NOW, timeout_s=5)
        assert received is not None
        assert alert_name(received.payload) == "ApiHighErrorRate"
        assert receiver.next_firing(NOW, timeout_s=0.2) is None
    finally:
        receiver.stop()

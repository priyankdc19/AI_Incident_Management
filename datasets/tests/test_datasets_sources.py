import httpx
import pytest
from incident_datasets.sources import _RetryReads


def _dropping_once(calls: list[str]):  # type: ignore[no-untyped-def]
    def handle(self: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        if len(calls) == 1:
            raise httpx.RemoteProtocolError("Server disconnected without sending a response.")
        return httpx.Response(200)

    return handle


def test_a_dropped_get_is_retried_once(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", _dropping_once(calls))
    with httpx.Client(transport=_RetryReads()) as client:
        assert client.get("http://stack/api").status_code == 200
    assert calls == ["GET", "GET"]


def test_a_dropped_post_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", _dropping_once(calls))
    with httpx.Client(transport=_RetryReads()) as client, pytest.raises(httpx.RemoteProtocolError):
        client.post("http://stack/faults/x/inject")
    assert calls == ["POST"]

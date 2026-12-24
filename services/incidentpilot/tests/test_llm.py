import json

import httpx
import pytest
from pydantic import SecretStr
from pydantic_settings import SettingsConfigDict

from incidentpilot.llm import LLMClient, LLMError, LLMSettings

SECRET = "sk-test-secret"  # noqa: S105


class _IsolatedSettings(LLMSettings):
    """Ignore the developer's real .env so tests are deterministic."""

    model_config = SettingsConfigDict(env_file=None, extra="ignore")


def _settings(key: str = SECRET) -> LLMSettings:
    return _IsolatedSettings(openrouter_api_key=SecretStr(key))


def _client(handler: httpx.MockTransport, key: str = SECRET) -> LLMClient:
    return LLMClient(_settings(key), transport=handler)


def test_chat_returns_reply_and_sends_bearer_key() -> None:
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers["authorization"]
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"choices": [{"message": {"content": "pong"}}]})

    result = _client(httpx.MockTransport(handler)).chat("ping")
    assert result.text == "pong"
    assert seen["auth"] == f"Bearer {SECRET}"
    assert seen["url"].endswith("/chat/completions")


def test_chat_without_key_fails_before_any_request() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request should be made")

    with pytest.raises(LLMError, match="OPENROUTER_API_KEY"):
        _client(httpx.MockTransport(handler), key="").chat("ping")


def test_chat_http_error_does_not_leak_key() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(401, json={"error": "no"}))
    with pytest.raises(LLMError) as info:
        _client(transport).chat("ping")
    assert "401" in str(info.value)
    assert SECRET not in str(info.value)


def test_chat_malformed_response_raises() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"choices": []}))
    with pytest.raises(LLMError, match="Unexpected chat response"):
        _client(transport).chat("ping")


def test_embed_returns_vector() -> None:
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json={"embeddings": [[0.1, 0.2, 0.3]]})
    )
    result = _client(transport).embed("hello")
    assert result.vector == [0.1, 0.2, 0.3]


def test_embed_connection_error_raises_llm_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(LLMError, match="ConnectError"):
        _client(httpx.MockTransport(handler)).embed("hello")


def test_chat_json_mode_and_usage_are_passed_through() -> None:
    sent: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        sent.update(json.loads(request.content))
        usage = {
            "prompt_tokens": 1200,
            "completion_tokens": 80,
            "prompt_tokens_details": {"cached_tokens": 1024},
            "cost": 0.0002,
        }
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "{}"}}], "usage": usage}
        )

    result = _client(httpx.MockTransport(handler)).chat("p", system="s", json_object=True)
    assert sent["response_format"] == {"type": "json_object"}
    assert sent["usage"] == {"include": True}
    assert (result.prompt_tokens, result.cached_tokens, result.completion_tokens) == (
        1200,
        1024,
        80,
    )
    assert result.cost_usd == 0.0002

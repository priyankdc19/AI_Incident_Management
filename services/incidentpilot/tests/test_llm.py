import json

import httpx
import pytest
from langchain_ollama import ChatOllama
from langchain_openai import ChatOpenAI
from pydantic import SecretStr
from pydantic_settings import SettingsConfigDict

from incidentpilot.llm import LLMClient, LLMError, LLMSettings, chat_model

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
        return httpx.Response(
            200, json={"choices": [{"message": {"role": "assistant", "content": "pong"}}]}
        )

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

    with pytest.raises(LLMError, match="Ollama failed"):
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
            200,
            json={"choices": [{"message": {"role": "assistant", "content": "{}"}}], "usage": usage},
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


def test_chat_model_is_the_agent_model_on_openrouter_without_retries() -> None:
    model = chat_model(_settings())
    assert isinstance(model, ChatOpenAI)
    assert model.model_name == "openai/gpt-6-luna"
    assert model.max_retries == 0


def test_chat_model_without_key_fails() -> None:
    with pytest.raises(LLMError, match="OPENROUTER_API_KEY"):
        chat_model(_settings(key=""))


def test_local_chat_model_is_the_ollama_fallback() -> None:
    model = chat_model(_settings(key=""), local=True)
    assert isinstance(model, ChatOllama)
    assert model.model == "qwen3:4b"

"""Provider-agnostic LLM client: chat via OpenRouter, embeddings via local Ollama."""

import time
from typing import Any

import httpx
from pydantic import BaseModel, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

TIMEOUT_SECONDS = 60.0


class LLMError(RuntimeError):
    """An LLM or embedding call failed. Messages never contain credentials."""


class LLMSettings(BaseSettings):
    """Connection settings read from environment variables (see `.env.example`)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    openrouter_api_key: SecretStr = SecretStr("")
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    llm_model: str = "openai/gpt-6-luna"
    ollama_base_url: str = "http://localhost:11434"
    embedding_model: str = "qwen3-embedding:0.6b"


class ChatResult(BaseModel):
    """A chat reply with the model that produced it and the call latency."""

    text: str
    model: str
    latency_seconds: float
    prompt_tokens: int = 0
    cached_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0


class EmbeddingResult(BaseModel):
    """An embedding vector with the model that produced it and the call latency."""

    vector: list[float]
    model: str
    latency_seconds: float


class LLMClient:
    """Thin client; business logic lives elsewhere. Inject `transport` in tests."""

    def __init__(self, settings: LLMSettings, transport: httpx.BaseTransport | None = None) -> None:
        self._settings = settings
        self._http = httpx.Client(timeout=TIMEOUT_SECONDS, transport=transport)

    def close(self) -> None:
        self._http.close()

    def chat(self, prompt: str, system: str | None = None, json_object: bool = False) -> ChatResult:
        """Send one chat turn to OpenRouter and return the reply text with its token usage.

        Keep `system` identical across calls so the provider can cache it (decision 43)."""
        key = self._settings.openrouter_api_key.get_secret_value()
        if not key:
            raise LLMError("OPENROUTER_API_KEY is not set")
        messages = [{"role": "user", "content": prompt}]
        if system:
            messages.insert(0, {"role": "system", "content": system})
        start = time.perf_counter()
        payload: dict[str, Any] = {
            "model": self._settings.llm_model,
            "messages": messages,
            "usage": {"include": True},
        }
        if json_object:
            payload["response_format"] = {"type": "json_object"}
        data = self._post(
            f"{self._settings.openrouter_base_url.rstrip('/')}/chat/completions",
            payload,
            headers={"Authorization": f"Bearer {key}"},
        )
        try:
            text = str(data["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("Unexpected chat response shape") from exc
        usage = data.get("usage") or {}
        return ChatResult(
            text=text,
            model=str(data.get("model", self._settings.llm_model)),
            latency_seconds=time.perf_counter() - start,
            prompt_tokens=int(usage.get("prompt_tokens", 0)),
            cached_tokens=int((usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0)),
            completion_tokens=int(usage.get("completion_tokens", 0)),
            cost_usd=float(usage.get("cost", 0.0)),
        )

    def embed(self, text: str) -> EmbeddingResult:
        """Embed one string with the local Ollama embedding model."""
        start = time.perf_counter()
        data = self._post(
            f"{self._settings.ollama_base_url.rstrip('/')}/api/embed",
            {"model": self._settings.embedding_model, "input": text},
        )
        try:
            vector = [float(x) for x in data["embeddings"][0]]
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise LLMError("Unexpected embedding response shape") from exc
        return EmbeddingResult(
            vector=vector,
            model=self._settings.embedding_model,
            latency_seconds=time.perf_counter() - start,
        )

    def _post(
        self, url: str, payload: dict[str, Any], headers: dict[str, str] | None = None
    ) -> dict[str, Any]:
        try:
            response = self._http.post(url, json=payload, headers=headers)
            response.raise_for_status()
            body: dict[str, Any] = response.json()
        except httpx.HTTPStatusError as exc:
            raise LLMError(f"HTTP {exc.response.status_code} from {url}") from None
        except (httpx.HTTPError, ValueError) as exc:
            raise LLMError(f"Request to {url} failed: {type(exc).__name__}") from None
        return body

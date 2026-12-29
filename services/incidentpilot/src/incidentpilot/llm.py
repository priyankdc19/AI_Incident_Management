"""Model access through LangChain adapters (decision 13): OpenRouter chat, Ollama embeddings.

Agents get a LangChain chat model from `chat_model()`. `LLMClient` keeps the text-in, text-out
interface used by the knowledge base and adds token usage and cost to every reply.
"""

import time
from typing import Any

import httpx
import ollama
import openai
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.runnables import Runnable
from langchain_ollama import ChatOllama, OllamaEmbeddings
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from incidentpilot import tracing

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
    fallback_llm_model: str = "qwen3:4b"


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


def chat_model(
    settings: LLMSettings, local: bool = False, http_client: httpx.Client | None = None
) -> BaseChatModel:
    """The agent model on OpenRouter, or the local Ollama fallback when `local` is set.

    Retries stay off here: the Phase 6 harness owns retries so it can count and audit them."""
    if local:
        return ChatOllama(
            model=settings.fallback_llm_model,
            base_url=settings.ollama_base_url,
            client_kwargs={"timeout": TIMEOUT_SECONDS},
        )
    key = settings.openrouter_api_key
    if not key.get_secret_value():
        raise LLMError("OPENROUTER_API_KEY is not set")
    return ChatOpenAI(
        model=settings.llm_model,
        base_url=settings.openrouter_base_url,
        api_key=key,
        timeout=TIMEOUT_SECONDS,
        max_retries=0,
        http_client=http_client,
        extra_body={"usage": {"include": True}},
    )


def json_mode(model: BaseChatModel) -> Runnable[list[BaseMessage], BaseMessage]:
    """The model constrained to reply with one JSON object."""
    if isinstance(model, ChatOllama):
        return model.bind(format="json")
    return model.bind(response_format={"type": "json_object"})


def usage(message: AIMessage, model: str, latency_seconds: float) -> ChatResult:
    """Text, tokens and cost of one reply; OpenRouter reports the cost in the raw usage."""
    tokens: dict[str, Any] = dict(message.usage_metadata or {})
    cost = (message.response_metadata.get("token_usage") or {}).get("cost") or 0.0
    return ChatResult(
        text=message.text,
        model=str(message.response_metadata.get("model_name", model)),
        latency_seconds=latency_seconds,
        prompt_tokens=tokens.get("input_tokens", 0),
        cached_tokens=tokens.get("input_token_details", {}).get("cache_read") or 0,
        completion_tokens=tokens.get("output_tokens", 0),
        cost_usd=float(cost),
    )


class LLMClient:
    """Thin client; business logic lives elsewhere. Inject `transport` in tests."""

    def __init__(self, settings: LLMSettings, transport: httpx.BaseTransport | None = None) -> None:
        self._settings = settings
        self._http = httpx.Client(timeout=TIMEOUT_SECONDS, transport=transport)
        self._chat: BaseChatModel | None = None
        client_kwargs: dict[str, object] = {"timeout": TIMEOUT_SECONDS}
        if transport is not None:
            client_kwargs["transport"] = transport
        self._embeddings = OllamaEmbeddings(
            model=settings.embedding_model,
            base_url=settings.ollama_base_url,
            client_kwargs=client_kwargs,
        )

    def close(self) -> None:
        self._http.close()

    def chat(self, prompt: str, system: str | None = None, json_object: bool = False) -> ChatResult:
        """Send one chat turn to OpenRouter and return the reply text with its token usage.

        Keep `system` identical across calls so the provider can cache it (decision 43)."""
        if self._chat is None:
            self._chat = chat_model(self._settings, http_client=self._http)
        messages: list[BaseMessage] = [HumanMessage(prompt)]
        if system:
            messages.insert(0, SystemMessage(system))
        model = json_mode(self._chat) if json_object else self._chat
        start = time.perf_counter()
        with tracing.generation("knowledge", messages) as traced:
            reply = self._invoke(model, messages)
            result = usage(reply, self._settings.llm_model, time.perf_counter() - start)
            traced.done(result.text, result)
        return result

    def _invoke(
        self, model: Runnable[list[BaseMessage], BaseMessage], messages: list[BaseMessage]
    ) -> AIMessage:
        try:
            reply = model.invoke(messages)
        except openai.APIStatusError as exc:
            raise LLMError(f"HTTP {exc.status_code} from OpenRouter") from None
        except openai.APIError as exc:
            raise LLMError(f"Request to OpenRouter failed: {type(exc).__name__}") from None
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("Unexpected chat response shape") from exc
        if not isinstance(reply, AIMessage):
            raise LLMError("Unexpected chat response shape")
        return reply

    def embed(self, text: str) -> EmbeddingResult:
        """Embed one string with the local Ollama embedding model."""
        start = time.perf_counter()
        try:
            vector = self._embeddings.embed_query(text)
        except ollama.ResponseError as exc:
            raise LLMError(f"HTTP {exc.status_code} from Ollama") from None
        except (ConnectionError, httpx.HTTPError) as exc:
            raise LLMError(f"Request to Ollama failed: {type(exc).__name__}") from None
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise LLMError("Unexpected embedding response shape") from exc
        return EmbeddingResult(
            vector=[float(x) for x in vector],
            model=self._settings.embedding_model,
            latency_seconds=time.perf_counter() - start,
        )

"""Langfuse traces (Phase 7, decision 67): one trace per incident, with a span for every workflow
step, model call, MCP tool call and retrieval.

Tracing is off until `configure()` finds both keys, so tests, CI and scripts without keys send
nothing. The trace id comes from the incident id, so every run of one incident (started, paused and
continued, resumed after approval) lands in the same trace. Spans are written by hand rather than by
the LangChain callback, which records tokens but not the cost OpenRouter reports for each call.
Secret arguments are redacted before anything leaves the process.
"""

import logging
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any, Literal, Protocol

from langchain_core.messages import BaseMessage
from langfuse import Langfuse, propagate_attributes
from opentelemetry.sdk.trace.export import SpanExporter
from opentelemetry.sdk.trace.sampling import Decision, TraceIdRatioBased
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from incidentpilot.redact import redact

logger = logging.getLogger(__name__)

SpanType = Literal["span", "agent", "chain", "tool", "retriever"]


class TracingSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    langfuse_public_key: str = ""
    langfuse_secret_key: SecretStr = SecretStr("")
    langfuse_base_url: str = "https://cloud.langfuse.com"
    # set false to keep tracing off even with keys (for example to save the free tier's units)
    langfuse_tracing: bool = True
    # share of incidents traced, decided from the trace id, so a case is always kept or always
    # dropped; the evaluation runner lowers it to stay within the free tier (decision 69)
    langfuse_sample_rate: float = Field(default=1.0, ge=0.0, le=1.0)

    @property
    def enabled(self) -> bool:
        has_keys = bool(self.langfuse_public_key and self.langfuse_secret_key.get_secret_value())
        return self.langfuse_tracing and has_keys


_client: Langfuse | None = None
_settings: TracingSettings | None = None


def _mask(*, data: Any, **_: Any) -> Any:
    return redact(data)


def configure(
    settings: TracingSettings | None = None, exporter: SpanExporter | None = None
) -> bool:
    """Turn tracing on if the settings allow it; `exporter` replaces the upload (tests)."""
    global _client, _settings
    settings = settings or TracingSettings()
    _settings = settings
    if not settings.enabled:
        _client = None
        logger.info("tracing is off: no Langfuse keys, or LANGFUSE_TRACING=false")
        return False
    _client = Langfuse(
        public_key=settings.langfuse_public_key,
        secret_key=settings.langfuse_secret_key.get_secret_value(),
        base_url=settings.langfuse_base_url,
        mask=_mask,
        span_exporter=exporter,
        sample_rate=settings.langfuse_sample_rate,
    )
    logger.info("tracing to Langfuse at %s", settings.langfuse_base_url)
    return True


def disable() -> None:
    global _client
    if _client is not None:
        _client.shutdown()
    _client = None


def flush() -> None:
    if _client is not None:
        _client.flush()


def trace_id(incident_id: str) -> str:
    """The incident's trace id: the same for every run of the incident."""
    return Langfuse.create_trace_id(seed=incident_id)


def sampled(trace: str) -> bool:
    """Whether this trace is sent: tracing is on and the trace id falls in the sample."""
    if _client is None or _settings is None:
        return False
    decision = TraceIdRatioBased(_settings.langfuse_sample_rate).should_sample(
        None, int(trace, 16), "incident"
    )
    return decision.decision is Decision.RECORD_AND_SAMPLE


def trace_url(trace: str) -> str | None:
    """A link to the trace. The public key is the project id (current Langfuse keys), so no
    request is needed; a key in the older `pk-lf-` form asks Langfuse for the project."""
    if _client is None or _settings is None:
        return None
    key = _settings.langfuse_public_key
    if key.startswith("pk-lf-"):
        return _client.get_trace_url(trace_id=trace)
    return f"{_settings.langfuse_base_url.rstrip('/')}/project/{key}/traces/{trace}"


class Observation:
    """A span that may be off: updates are dropped when tracing is not configured."""

    def __init__(self, span: Any = None) -> None:
        self._span = span

    def update(self, **fields: Any) -> None:
        if self._span is not None:
            self._span.update(**fields)


class Usage(Protocol):
    """What a model call cost: `LLMCall` and `ChatResult` both have these fields."""

    model: str
    prompt_tokens: int
    cached_tokens: int
    completion_tokens: int
    cost_usd: float


class Generation(Observation):
    def done(self, output: str, usage: Usage) -> None:
        """Record the reply with the tokens and the cost OpenRouter reported."""
        self.update(
            output=output,
            model=usage.model,
            usage_details={
                "input": usage.prompt_tokens,
                "output": usage.completion_tokens,
                "cache_read_input_tokens": usage.cached_tokens,
            },
            cost_details={"total": usage.cost_usd},
        )


@contextmanager
def incident(incident_id: str, source: str) -> Iterator[str | None]:
    """The root span of one run of an incident; yields the trace id, or None when off."""
    if _client is None:
        yield None
        return
    trace = trace_id(incident_id)
    with (
        _client.start_as_current_observation(
            name=f"incident {source}",
            as_type="chain",
            trace_context={"trace_id": trace},
            metadata={"incident_id": incident_id, "source": source},
        ),
        propagate_attributes(session_id=incident_id, trace_name="incident", tags=[source]),
    ):
        yield trace


@contextmanager
def span(
    name: str, as_type: SpanType = "span", input: Any = None, metadata: Any = None
) -> Iterator[Observation]:
    if _client is None:
        yield Observation()
        return
    with _client.start_as_current_observation(
        name=name, as_type=as_type, input=input, metadata=metadata
    ) as opened:
        yield Observation(opened)


@contextmanager
def generation(name: str, messages: Sequence[BaseMessage]) -> Iterator[Generation]:
    """One model call; call `done()` on the result with the reply and its usage."""
    if _client is None:
        yield Generation()
        return
    sent = [{"role": m.type, "content": m.content} for m in messages]
    with _client.start_as_current_observation(
        name=name, as_type="generation", input=sent
    ) as opened:
        yield Generation(opened)


def score(trace: str, name: str, value: bool | float, comment: str = "") -> None:
    """An evaluation score on a trace. The id is fixed per trace and name, so scoring a run
    again replaces its scores instead of adding more."""
    if _client is None:
        return
    _client.create_score(
        name=name,
        value=float(value),
        trace_id=trace,
        score_id=f"{trace}-{name}",
        data_type="BOOLEAN" if isinstance(value, bool) else "NUMERIC",
        comment=comment or None,
    )

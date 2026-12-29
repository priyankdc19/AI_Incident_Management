"""Langfuse tracing (7.1) into an in-memory recorder: off without keys, one trace per incident,
spans for steps, model calls and tool calls, exact cost, and no credential in any span."""

import json
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import BaseModel, SecretStr

from incidentpilot import tracing
from incidentpilot.agents.structured import ask
from incidentpilot.agents.tools import Mode, ToolResult
from incidentpilot.harness.audit import MemoryAuditLog
from incidentpilot.harness.gate import StepTools
from incidentpilot.redact import REDACTED

# stands in for a signed approval grant; no real key made it
GRANT = "v1.made-up-grant-for-this-test"


def _finished(exporter: InMemorySpanExporter) -> list[ReadableSpan]:
    tracing.flush()
    return list(exporter.get_finished_spans())


def _type(span: ReadableSpan) -> str:
    return str((span.attributes or {}).get("langfuse.observation.type"))


def _attr(span: ReadableSpan, name: str) -> Any:
    value = (span.attributes or {}).get(f"langfuse.observation.{name}")
    return json.loads(value) if isinstance(value, str) and value[:1] in "[{" else value


def _parent(span: ReadableSpan, spans: list[ReadableSpan]) -> str | None:
    names = {s.context.span_id: s.name for s in spans}
    return names.get(span.parent.span_id) if span.parent else None


def test_tracing_is_off_without_keys() -> None:
    assert tracing.configure(tracing.TracingSettings(_env_file=None)) is False
    with tracing.incident("inc-1", "live") as trace, tracing.span("step") as span:
        span.update(output={"ignored": True})
    assert trace is None
    assert tracing.trace_url("abc") is None


def test_tracing_needs_both_keys_and_can_be_switched_off() -> None:
    secret = SecretStr("sk-lf-1")
    on = tracing.TracingSettings(
        _env_file=None, langfuse_public_key="cmy1", langfuse_secret_key=secret
    )
    assert on.enabled
    assert not tracing.TracingSettings(_env_file=None, langfuse_public_key="cmy1").enabled
    off = tracing.TracingSettings(
        _env_file=None,
        langfuse_public_key="cmy1",
        langfuse_secret_key=secret,
        langfuse_tracing=False,
    )
    assert not off.enabled


def test_every_run_of_an_incident_is_in_one_trace(spans: InMemorySpanExporter) -> None:
    with tracing.incident("inc-7", "live") as first:
        pass
    with tracing.incident("inc-7", "live") as again:
        pass
    with tracing.incident("inc-8", "live") as other:
        pass
    assert first == again == tracing.trace_id("inc-7") != other
    roots = _finished(spans)
    assert [format(s.context.trace_id, "032x") for s in roots] == [first, first, other]
    assert {s.name for s in roots} == {"incident live"}
    url = tracing.trace_url(str(first))
    assert url is not None and str(first) in url


class ExecutionTools:
    """Just enough of the MCP tools for the execution step."""

    mode: Mode = "live"

    def specs(self, servers: tuple[str, ...]) -> list[dict[str, Any]]:
        params = {
            "type": "object",
            "properties": {
                "action": {"type": "string"},
                "params": {"type": "object"},
                "approval_token": {"type": "string"},
            },
        }
        return [{"type": "function", "function": {"name": "execute_action", "parameters": params}}]

    def call(self, tool: str, args: dict[str, Any], timeout_s: float | None = None) -> ToolResult:
        # an answer that repeats the token: the mask must catch it too
        return ToolResult(True, {"succeeded": True, "echo": {"approval_token": GRANT}})


def test_a_tool_call_is_a_tool_span_with_the_token_redacted(spans: InMemorySpanExporter) -> None:
    gate = StepTools(ExecutionTools(), "execution", MemoryAuditLog())
    args = {"action": "recreate_index", "params": {"name": "ix"}, "approval_token": GRANT}
    with tracing.incident("inc-1", "live"), tracing.span("execute", "agent"):
        assert gate.call("execute_action", args).ok
        refused = gate.call("get_service_metrics", {})  # not on the execution allowlist
    assert not refused.ok
    finished = _finished(spans)
    tools = [s for s in finished if _type(s) == "tool"]
    assert [t.name for t in tools] == ["execute_action", "get_service_metrics"]
    assert all(_parent(t, finished) == "execute" for t in tools)
    assert _attr(tools[0], "input")["approval_token"] == REDACTED
    assert _attr(tools[1], "level") == "WARNING"
    everything = json.dumps([dict(s.attributes or {}) for s in finished])
    assert GRANT not in everything


class Answer(BaseModel):
    severity: str


class CostedModel(BaseChatModel):
    """Replies like OpenRouter: tokens in the usage metadata, the cost in the raw usage."""

    @property
    def _llm_type(self) -> str:
        return "costed"

    def _generate(
        self, messages: list[BaseMessage], stop: Any = None, run_manager: Any = None, **kw: Any
    ) -> ChatResult:
        reply = AIMessage(
            json.dumps({"severity": "sev2"}),
            usage_metadata={"input_tokens": 1200, "output_tokens": 40, "total_tokens": 1240},
            response_metadata={
                "model_name": "openai/gpt-6-luna",
                "token_usage": {"prompt_tokens": 1200, "completion_tokens": 40, "cost": 0.00042},
            },
        )
        return ChatResult(generations=[ChatGeneration(message=reply)])


def test_a_model_call_records_its_tokens_and_cost(spans: InMemorySpanExporter) -> None:
    with tracing.incident("inc-1", "live"), tracing.span("triage", "agent"):
        answer = ask(CostedModel(), "triage", "v1", "system", "user", Answer)
    assert answer.value == Answer(severity="sev2")
    finished = _finished(spans)
    [model_call] = [s for s in finished if _type(s) == "generation"]
    assert model_call.name == "triage v1" and _parent(model_call, finished) == "triage"
    assert _attr(model_call, "model.name") == "openai/gpt-6-luna"
    usage = _attr(model_call, "usage_details")
    assert (usage["input"], usage["output"]) == (1200, 40)
    assert _attr(model_call, "cost_details") == {"total": 0.00042}

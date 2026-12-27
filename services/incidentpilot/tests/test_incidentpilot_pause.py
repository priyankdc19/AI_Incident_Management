"""Pause kinds, their resume rules, and which model failures are worth waiting out (6.4)."""

from datetime import UTC, datetime, timedelta

import httpx
import httpx2
import openai
import pytest

from incidentpilot.harness.pause import RULES, PausedError, model_stop, resume_at
from incidentpilot.llm import LLMError

NOW = datetime(2026, 12, 27, 9, 30, tzinfo=UTC)
# the openai SDK has its own HTTP types (httpx2); the Ollama client uses httpx
REQUEST = httpx2.Request("POST", "https://openrouter.ai/api/v1/chat/completions")


def _response(status: int) -> httpx2.Response:
    return httpx2.Response(status, request=REQUEST)


@pytest.mark.parametrize(("before", "minutes"), [(0, 1), (1, 5), (2, 15), (3, 30), (9, 30)])
def test_a_server_or_model_outage_backs_off(before: int, minutes: int) -> None:
    for kind in ("model", "tool_server"):
        assert resume_at(kind, before, NOW) == NOW + timedelta(minutes=minutes)


def test_a_used_up_daily_model_budget_waits_for_the_reset() -> None:
    assert resume_at("model_budget", 0, NOW) == datetime(2026, 12, 28, tzinfo=UTC)


def test_the_incident_budget_the_step_limit_and_a_manual_pause_wait_for_a_person() -> None:
    for kind in ("budget", "step_limit", "manual"):
        assert RULES[kind] == "person" and resume_at(kind, 0, NOW) is None
    assert RULES["crash"] == "on_start"


def _wrapped(error: Exception) -> LLMError:
    """What LLMClient raises: its own error, `from None`, so the message has no credentials."""
    try:
        try:
            raise error
        except Exception:
            raise LLMError("Request to OpenRouter failed") from None
    except LLMError as wrapped:
        return wrapped


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        (openai.RateLimitError("slow down", response=_response(429), body=None), "model"),
        (openai.APITimeoutError(request=REQUEST), "model"),
        (openai.APIConnectionError(request=REQUEST), "model"),
        (openai.InternalServerError("bad gateway", response=_response(502), body=None), "model"),
        (
            openai.PermissionDeniedError(
                "Workspace budget exceeded", response=_response(403), body=None
            ),
            "model_budget",
        ),
        (_wrapped(openai.RateLimitError("slow", response=_response(429), body=None)), "model"),
        (_wrapped(httpx.ConnectError("refused")), "model"),
    ],
)
def test_model_failures_worth_waiting_out_become_pauses(error: Exception, kind: str) -> None:
    pause = model_stop(error)
    assert isinstance(pause, PausedError) and pause.kind == kind


@pytest.mark.parametrize(
    "error",
    [
        openai.PermissionDeniedError("forbidden", response=_response(403), body=None),
        openai.BadRequestError("bad request", response=_response(400), body=None),
        httpx.ConnectError("refused"),  # not from the model client: it may be Qdrant
        ValueError("a bug"),
        LLMError("Unexpected chat response shape"),
    ],
)
def test_other_failures_are_not_pauses(error: Exception) -> None:
    assert model_stop(error) is None

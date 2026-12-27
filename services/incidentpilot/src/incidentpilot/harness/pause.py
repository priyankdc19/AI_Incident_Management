"""Pausing a live incident instead of giving up on it (decision 51).

When a live incident cannot take its next step, the harness raises `PausedError` before the step
runs. LangGraph saves nothing for a step that raised, so the checkpoint still ends at the last
finished step, and resuming runs the stopped step again. The runner records the pause on the
incident with its kind and reason, and the kind's rule says how it resumes:

- `backoff`: resumes by itself after 1, 5, 15, then every 30 minutes (the model or the tool
  server is down, or the model is rate-limited);
- `daily_reset`: resumes by itself when the model's daily budget resets (00:00 UTC);
- `person`: waits until a person continues it or hands it over (the incident's own token, cost
  or step budget is used up, or a person paused it);
- `on_start`: the API resumes it when it starts again (it was running when the API stopped).

Waiting for an approval is not a pause: it is the LangGraph interrupt (decision 57). Replay and
evaluation runs never pause; they hand the incident over as before.
"""

from datetime import UTC, datetime, time, timedelta
from typing import Literal

import httpx
import openai

from incidentpilot.llm import LLMError

PauseKind = Literal[
    "model", "model_budget", "tool_server", "budget", "step_limit", "manual", "crash"
]
Rule = Literal["backoff", "daily_reset", "person", "on_start"]

RULES: dict[PauseKind, Rule] = {
    "model": "backoff",
    "model_budget": "daily_reset",
    "tool_server": "backoff",
    "budget": "person",
    "step_limit": "person",
    "manual": "person",
    "crash": "on_start",
}
BACKOFF_MINUTES = (1, 5, 15, 30)


class PausedError(Exception):
    """The incident cannot take its next step now; nothing of the step has been saved."""

    def __init__(self, kind: PauseKind, reason: str) -> None:
        super().__init__(reason)
        self.kind, self.reason = kind, reason


def resume_at(kind: PauseKind, pauses_before: int, now: datetime) -> datetime | None:
    """When a pause of this kind may resume by itself, or None if a person must decide.
    `pauses_before` counts the earlier automatic pauses in a row, for the back-off."""
    rule = RULES[kind]
    if rule == "backoff":
        minutes = BACKOFF_MINUTES[min(pauses_before, len(BACKOFF_MINUTES) - 1)]
        return now + timedelta(minutes=minutes)
    if rule == "daily_reset":
        return datetime.combine(now.date() + timedelta(days=1), time(), tzinfo=UTC)
    if rule == "on_start":
        return now
    return None


def model_stop(error: BaseException) -> PausedError | None:
    """A model failure worth waiting out, as a pause; None for anything else (a bug stays an
    error). OpenRouter answers 403 with "budget" in the message when the daily budget is used."""
    # LLMClient raises `from None` to keep credentials out of messages; the original error is
    # still kept as the context
    inner = (error.__cause__ or error.__context__) if isinstance(error, LLMError) else None
    cause = inner or error
    if isinstance(cause, openai.PermissionDeniedError) and "budget" in str(cause).lower():
        return PausedError("model_budget", "the model's daily budget is used up")
    if isinstance(cause, openai.RateLimitError):
        return PausedError("model", "the model is rate-limited")
    if isinstance(cause, openai.APIConnectionError | openai.InternalServerError):
        # APITimeoutError is an APIConnectionError
        return PausedError("model", f"the model is unavailable: {type(cause).__name__}")
    if isinstance(error, LLMError) and isinstance(cause, httpx.TransportError | ConnectionError):
        # only when our model client says so: a bare connection error may be Qdrant's
        return PausedError("model", f"the model is unavailable: {type(cause).__name__}")
    return None

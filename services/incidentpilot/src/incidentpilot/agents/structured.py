"""One structured agent call: JSON out, validated against a Pydantic model, retried once, else
None."""

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel, ValidationError

from incidentpilot import tracing
from incidentpilot.llm import json_mode, usage
from incidentpilot.workflow.state import LLMCall

RETRY = (
    "Your reply could not be used. Problems:\n{problems}\n"
    "Reply again with one corrected JSON object that matches the schema."
)


@dataclass
class Answer[T: BaseModel]:
    value: T | None
    calls: list[LLMCall] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def record(agent: str, version: str, reply: AIMessage, model: str, seconds: float) -> LLMCall:
    result = usage(reply, model, seconds)
    return LLMCall(
        agent=agent,
        prompt_version=version,
        model=result.model,
        prompt_tokens=result.prompt_tokens,
        cached_tokens=result.cached_tokens,
        completion_tokens=result.completion_tokens,
        cost_usd=result.cost_usd,
        seconds=round(seconds, 3),
    )


def _errors(error: ValidationError) -> list[str]:
    return [f"{'.'.join(map(str, e['loc'])) or 'reply'}: {e['msg']}" for e in error.errors()[:5]]


def ask[T: BaseModel](
    model: BaseChatModel,
    agent: str,
    version: str,
    system: str,
    user: str,
    output: type[T],
    check: Callable[[T], list[str]] | None = None,
) -> Answer[T]:
    """Parse failures and failed checks are sent back once; a second failure returns no value."""
    messages: list[BaseMessage] = [SystemMessage(system), HumanMessage(user)]
    answer: Answer[T] = Answer(value=None)
    bound = json_mode(model)
    for _ in range(2):
        start = time.perf_counter()
        with tracing.generation(f"{agent} {version}", messages) as traced:
            reply = bound.invoke(messages)
            if not isinstance(reply, AIMessage):
                raise TypeError(f"chat model returned {type(reply).__name__}")
            call = record(agent, version, reply, model_name(model), time.perf_counter() - start)
            traced.done(reply.text, call)
        answer.calls.append(call)
        try:
            value = output.model_validate_json(reply.text)
            answer.problems = check(value) if check else []
        except ValidationError as error:
            answer.problems = _errors(error)
        if not answer.problems:
            answer.value = value
            return answer
        retry = RETRY.format(problems="\n".join(f"- {p}" for p in answer.problems))
        messages += [reply, HumanMessage(retry)]
    return answer


def model_name(model: BaseChatModel) -> str:
    return str(getattr(model, "model_name", None) or getattr(model, "model", "unknown"))

"""Investigation: the model chooses MCP tools itself, in a bounded loop, then summarises each
result.

Each tool result becomes evidence with an id. Within the round the model sees results in full
(fenced); later steps see only the one-line summaries it writes in `finish_investigation`.
"""

import time
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from pydantic import BaseModel, ValidationError

from incidentpilot.agents.common import alert_block, evidence_block
from incidentpilot.agents.prompting import compact, fence, system_prompt
from incidentpilot.agents.structured import model_name, record
from incidentpilot.agents.tools import INVESTIGATION, McpTools
from incidentpilot.workflow.state import Evidence, IncidentState, LLMCall, TimelineEvent

VERSION = "v1"
FINISH = "finish_investigation"
FALLBACK_CHARS = 300
NUDGE = f"Call a tool, or call {FINISH} with a one-line summary for each evidence id."


class Note(BaseModel):
    id: str
    summary: str


class Finish(BaseModel):
    notes: list[Note]


FINISH_SPEC: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": FINISH,
        "description": "End the investigation round with a one-line summary for each evidence id.",
        "parameters": Finish.model_json_schema(),
    },
}


class InvestigationAgent:
    def __init__(
        self,
        model: BaseChatModel,
        tools: McpTools,
        rounds_total: int,
        max_turns: int,
        max_tool_calls: int,
    ) -> None:
        self.tools, self.rounds_total = tools, rounds_total
        self.max_turns, self.max_tool_calls = max_turns, max_tool_calls
        specs = tools.specs(INVESTIGATION)
        self.allowed = {s["function"]["name"] for s in specs}
        self.model = model
        self.bound = model.bind_tools([*specs, FINISH_SPEC])
        self.system = system_prompt("investigation", VERSION)

    def _user(self, state: IncidentState) -> str:
        parts = [alert_block(state)]
        if state.triage is not None:
            parts.append("## Triage\n" + fence("triage", compact(state.triage.model_dump())))
        if state.evidence:
            parts.append(evidence_block(state.evidence, "Evidence from earlier rounds"))
        if state.diagnosis is not None and state.diagnosis.next_checks:
            checks = "\n".join(state.diagnosis.next_checks)
            parts.append("## Checks the diagnosis asked for\n" + fence("diagnosis", checks))
        parts.append(
            f"Investigation round {state.investigation_rounds + 1} of {self.rounds_total}."
        )
        return "\n\n".join(parts)

    def __call__(self, state: IncidentState) -> dict[str, Any]:
        messages: list[BaseMessage] = [
            SystemMessage(self.system),
            HumanMessage(self._user(state)),
        ]
        calls: list[LLMCall] = []
        found: list[Evidence] = []
        notes: dict[str, str] | None = None
        used = 0
        for _ in range(self.max_turns):
            start = time.perf_counter()
            reply = self.bound.invoke(messages)
            if not isinstance(reply, AIMessage):
                raise TypeError(f"chat model returned {type(reply).__name__}")
            seconds = time.perf_counter() - start
            calls.append(record("investigation", VERSION, reply, model_name(self.model), seconds))
            messages.append(reply)
            if not reply.tool_calls:
                messages.append(HumanMessage(NUDGE))
                continue
            for call in reply.tool_calls:
                name, args, call_id = call["name"], call["args"], call["id"] or ""
                if name == FINISH:
                    try:
                        finish = Finish.model_validate(args)
                    except ValidationError as error:
                        content = f"could not read the notes: {error.errors()[0]['msg']}"
                    else:
                        notes = {n.id: n.summary for n in finish.notes}
                        content = "recorded"
                elif name not in self.allowed:
                    content = "refused: this tool is not available to the investigation"
                elif used >= self.max_tool_calls:
                    content = f"refused: the tool-call limit for this round is used; call {FINISH}"
                else:
                    used += 1
                    evidence = self._run(name, args, len(state.evidence) + len(found) + 1)
                    found.append(evidence)
                    content = f"evidence id {evidence.id}\n" + fence(name, compact(evidence.data))
                messages.append(ToolMessage(content, tool_call_id=call_id))
            if notes is not None:
                break
        for evidence in found:
            evidence.summary = (notes or {}).get(evidence.id) or evidence.summary
        update: dict[str, Any] = {"evidence": found, "llm_calls": calls}
        if notes is None:
            note = f"turn limit reached after {used} tool calls; summaries are truncated results"
            update["timeline"] = [TimelineEvent(node="investigate", note=note)]
        return update

    def _run(self, tool: str, args: dict[str, Any], number: int) -> Evidence:
        result = self.tools.call(tool, args)
        fallback = compact(result.data)[:FALLBACK_CHARS]
        return Evidence(
            id=f"ev-{number}",
            tool=tool,
            args=args,
            ok=result.ok,
            summary=fallback,
            data=result.data,
        )

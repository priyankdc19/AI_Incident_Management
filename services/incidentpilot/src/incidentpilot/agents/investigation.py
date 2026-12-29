"""Investigation: the model chooses MCP tools itself, in a bounded loop, then summarises each
result.

Each call is one model turn and is its own checkpointed workflow step: the round's turns are kept
in the state, so a paused or crashed round goes on from its last finished turn (decision 51). The
harness checks the step limit and the budget before every turn. Each tool result becomes evidence
with an id. Within the round the model sees results in full
(fenced); later steps see only the one-line summaries it writes in `finish_investigation`.
"""

import time
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from pydantic import BaseModel, ValidationError

from incidentpilot import tracing
from incidentpilot.agents.common import alert_block, evidence_block
from incidentpilot.agents.prompting import compact, fence, system_prompt
from incidentpilot.agents.structured import model_name, record
from incidentpilot.harness.audit import AuditLog
from incidentpilot.harness.gate import StepTools, Tools
from incidentpilot.harness.injection import flag_events
from incidentpilot.harness.policy import CallPolicy
from incidentpilot.workflow.state import (
    Evidence,
    IncidentState,
    InvestigationTurn,
    TimelineEvent,
    ToolCallRecord,
)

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
        tools: Tools,
        audit: AuditLog,
        rounds_total: int,
        max_turns: int,
        max_tool_calls: int,
        policy: CallPolicy | None = None,
    ) -> None:
        self.tools = StepTools(tools, "investigation", audit, policy)
        self.rounds_total = rounds_total
        self.max_turns, self.max_tool_calls = max_turns, max_tool_calls
        specs = self.tools.specs()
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

    def _messages(self, state: IncidentState) -> list[BaseMessage]:
        """The round's conversation so far, rebuilt from the saved turns."""
        messages: list[BaseMessage] = [SystemMessage(self.system), HumanMessage(self._user(state))]
        for turn in state.round_turns:
            calls = [{"name": c.name, "args": c.args, "id": c.id} for c in turn.tool_calls]
            messages.append(AIMessage(content=turn.reply, tool_calls=calls))
            if not turn.tool_calls:
                messages.append(HumanMessage(NUDGE))
            for call, result in zip(turn.tool_calls, turn.results, strict=True):
                messages.append(ToolMessage(result, tool_call_id=call.id))
        return messages

    def __call__(self, state: IncidentState) -> dict[str, Any]:
        """One model turn and its tool calls. The round ends when the model writes its notes or
        the turn limit is reached; until then the turn is saved and the next one follows."""
        found = list(state.round_evidence)
        start = time.perf_counter()
        messages = self._messages(state)
        with tracing.generation(f"investigation {VERSION}", messages) as traced:
            reply = self.bound.invoke(messages)
            if not isinstance(reply, AIMessage):
                raise TypeError(f"chat model returned {type(reply).__name__}")
            seconds = time.perf_counter() - start
            call_record = record("investigation", VERSION, reply, model_name(self.model), seconds)
            asked = [c["name"] for c in reply.tool_calls]
            traced.done(reply.text or f"tool calls: {', '.join(asked)}", call_record)
        turn = InvestigationTurn(reply=reply.content if isinstance(reply.content, str) else "")
        notes: dict[str, str] | None = None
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
            elif name not in self.tools.allowed:
                # the gate refuses it and writes the attempt to the audit log
                content = self.tools.call(name, args).data["error"]
            elif len(found) >= self.max_tool_calls:
                content = f"refused: the tool-call limit for this round is used; call {FINISH}"
            else:
                evidence = self._run(name, args, len(state.evidence) + len(found) + 1)
                found.append(evidence)
                content = f"evidence id {evidence.id}\n" + fence(name, compact(evidence.data))
            turn.tool_calls.append(ToolCallRecord(id=call_id, name=name, args=args))
            turn.results.append(content)
        turns = [*state.round_turns, turn]
        if notes is None and len(turns) < self.max_turns:
            return {"round_turns": turns, "round_evidence": found, "llm_calls": [call_record]}
        for evidence in found:
            evidence.summary = (notes or {}).get(evidence.id) or evidence.summary
        timeline = flag_events("investigate", found)
        if notes is None:
            used = len(found)
            note = f"turn limit reached after {used} tool calls; summaries are truncated results"
            timeline.append(TimelineEvent(node="investigate", note=note))
        update: dict[str, Any] = {
            "evidence": found,
            "llm_calls": [call_record],
            "round_turns": [],
            "round_evidence": [],
        }
        if timeline:
            update["timeline"] = timeline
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
            flags=list(result.flags),
        )

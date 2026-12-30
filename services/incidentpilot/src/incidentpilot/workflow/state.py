"""The incident workflow's typed state: one object passed between nodes, checkpointed after each.

Lists that several nodes add to (evidence, timeline) use a reducer: a node returns only new items.
"""

import operator
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from incident_catalog import ACTIONS, ActionKind, Proposal, RootCauseCode
from pydantic import BaseModel, Field

from incidentpilot.knowledge.retrieve import Hit, Knowledge, Usage

Severity = Literal["sev1", "sev2", "sev3", "sev4"]
Signal = Literal["availability", "errors", "latency", "backlog", "data"]
Outcome = Literal["resolved", "closed_no_action", "escalated"]
Source = Literal["live", "replay"]
ApprovalStatus = Literal["approved", "rejected", "revision_requested", "expired"]


class Alert(BaseModel):
    """The alert that opened the incident, from the Alertmanager webhook."""

    name: str
    service: str
    signal: str
    summary: str
    starts_at: str
    fingerprint: str

    @classmethod
    def from_webhook(cls, payload: dict[str, Any]) -> "Alert":
        """The first firing alert of a webhook payload."""
        return cls.from_alertmanager(next(a for a in payload["alerts"] if a["status"] == "firing"))

    @classmethod
    def from_alertmanager(cls, alert: dict[str, Any]) -> "Alert":
        """One entry of a webhook's `alerts` list."""
        labels, annotations = alert["labels"], alert.get("annotations", {})
        return cls(
            name=labels["alertname"],
            service=labels.get("service", ""),
            signal=labels.get("signal", ""),
            summary=annotations.get("summary", ""),
            starts_at=alert["startsAt"],
            fingerprint=alert["fingerprint"],
        )


class Triage(BaseModel):
    severity: Severity
    signal: Signal
    summary: str


class Evidence(BaseModel):
    """One tool result. Later steps see `id` and `summary` only (decision 43)."""

    id: str
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)
    ok: bool = True
    summary: str
    data: dict[str, Any] = Field(default_factory=dict)
    # instruction-like text in the result, shown to the approver; never blocks (decision 35)
    flags: list[str] = Field(default_factory=list)


class Fact(BaseModel):
    statement: str
    evidence_ids: list[str] = Field(min_length=1)


class RuledOut(BaseModel):
    cause: str
    reason: str
    evidence_ids: list[str] = Field(min_length=1)


class Diagnosis(BaseModel):
    """Facts (cited) and hypotheses are separate; at least one alternative must be ruled out."""

    root_cause: str
    root_cause_code: RootCauseCode
    confidence: float = Field(ge=0.0, le=1.0)
    confirmed_facts: list[Fact] = Field(min_length=1)
    hypotheses: list[str] = Field(default_factory=list)
    ruled_out: list[RuledOut] = Field(min_length=1)
    citations: list[str] = Field(default_factory=list)
    enough_evidence: bool
    next_checks: list[str] = Field(default_factory=list)


class RemediationProposal(Proposal):
    """A catalog action (validated by `Proposal`) with its risk and expected effect."""

    risk: Literal["low", "medium", "high"]
    expected_effect: str
    rationale: str = ""
    version: int = 1

    @property
    def kind(self) -> ActionKind:
        return ACTIONS[self.action].kind


class ApprovalDecision(BaseModel):
    """What a person sends to resume an incident waiting at the approval step. It names the
    approval it answers, so a decision cannot land on a different proposal."""

    approval_id: str
    decision: Literal["approve", "reject", "request_revision"]
    by: str = Field(min_length=1)
    comment: str = ""


class Verification(BaseModel):
    """`observed` is false in replay: a recording cannot show what happens after it ends."""

    recovered: bool
    observed: bool = True
    summary: str
    evidence_ids: list[str] = Field(default_factory=list)


class LLMCall(BaseModel):
    """One model call (or, for knowledge, one retrieval's calls): model id, tokens and cost."""

    agent: str
    prompt_version: str
    model: str
    calls: int = 1
    prompt_tokens: int = 0
    cached_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0


class ToolCallRecord(BaseModel):
    id: str
    name: str
    args: dict[str, Any] = Field(default_factory=dict)


class InvestigationTurn(BaseModel):
    """One model turn of an investigation round and what each tool call answered, saved so a
    resumed round goes on from its last finished turn (decision 51)."""

    reply: str = ""
    tool_calls: list[ToolCallRecord] = Field(default_factory=list)
    results: list[str] = Field(default_factory=list)


class TimelineEvent(BaseModel):
    at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    node: str
    seconds: float = 0.0
    note: str = ""
    # "note": something to show next to a step, not a run of it (the step limit counts steps)
    kind: Literal["step", "note"] = "step"


class IncidentState(BaseModel):
    incident_id: str
    source: Source
    bundle_id: str | None = None
    alert: Alert
    triage: Triage | None = None
    evidence: Annotated[list[Evidence], operator.add] = Field(default_factory=list)
    investigation_rounds: int = 0
    # the round in progress: its turns, the evidence found so far and its time; empty between
    # rounds (each turn is its own checkpointed step)
    round_turns: list[InvestigationTurn] = Field(default_factory=list)
    round_evidence: list[Evidence] = Field(default_factory=list)
    round_seconds: float = 0.0
    knowledge: Knowledge | None = None
    diagnosis: Diagnosis | None = None
    proposal: RemediationProposal | None = None
    approval_id: str | None = None
    approval_status: ApprovalStatus | None = None
    approval_by: str | None = None
    approval_comment: str | None = None
    verification: Verification | None = None
    escalation_reason: str | None = None
    outcome: Outcome | None = None
    report: str | None = None
    timeline: Annotated[list[TimelineEvent], operator.add] = Field(default_factory=list)
    llm_calls: Annotated[list[LLMCall], operator.add] = Field(default_factory=list)
    # how many times a person allowed another full step and token/cost budget after a pause
    allowances: int = 0
    # minutes the incident was stopped (paused, or the API down) with evidence already collected
    stopped_minutes: float = 0.0


# Every class a checkpoint may contain; the checkpointer refuses to rebuild anything else.
STATE_TYPES: tuple[type[BaseModel], ...] = (
    IncidentState,
    Alert,
    Triage,
    Evidence,
    Fact,
    RuledOut,
    Diagnosis,
    RemediationProposal,
    Verification,
    ApprovalDecision,
    TimelineEvent,
    ToolCallRecord,
    InvestigationTurn,
    LLMCall,
    Knowledge,
    Hit,
    Usage,
)

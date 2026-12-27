"""Approval records: each one is bound to an incident, an action, its parameters and the proposal
version, and expires.

The id comes from the incident and the version, so the approval step, which LangGraph runs again
from the top on resume, finds the same record instead of opening a second one. A new proposal
version gets a new record, so a changed proposal never inherits an earlier approval.
"""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol

from psycopg import Connection
from psycopg.rows import DictRow
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field

from incidentpilot.workflow.state import ApprovalDecision, RemediationProposal

ApprovalRecordStatus = Literal[
    "pending", "approved", "rejected", "revision_requested", "expired", "consumed"
]
DECIDED: dict[str, ApprovalRecordStatus] = {
    "approve": "approved",
    "reject": "rejected",
    "request_revision": "revision_requested",
}
Clock = Callable[[], datetime]

DDL = """
CREATE TABLE IF NOT EXISTS approvals (
    approval_id text PRIMARY KEY,
    incident_id text NOT NULL,
    action text NOT NULL,
    params jsonb NOT NULL,
    proposal_version integer NOT NULL,
    status text NOT NULL,
    created_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    decided_at timestamptz,
    decided_by text,
    comment text,
    request jsonb NOT NULL DEFAULT '{}'
)
"""


def utc_now() -> datetime:
    return datetime.now(UTC)


class Approval(BaseModel):
    approval_id: str
    incident_id: str
    action: str
    params: dict[str, Any]
    proposal_version: int
    status: ApprovalRecordStatus
    created_at: datetime
    expires_at: datetime
    decided_at: datetime | None = None
    decided_by: str | None = None
    comment: str | None = None
    # what the approver is shown: the proposal, the diagnosis, flagged evidence
    request: dict[str, Any] = Field(default_factory=dict)

    def binds(self, incident_id: str, proposal: RemediationProposal) -> bool:
        return (self.incident_id, self.action, self.params, self.proposal_version) == (
            incident_id,
            proposal.action,
            proposal.params,
            proposal.version,
        )

    def expired(self, now: datetime) -> bool:
        return self.status == "expired" or now >= self.expires_at

    def problem(self, incident_id: str, proposal: RemediationProposal, now: datetime) -> str | None:
        """Why this approval does not allow running the proposal now, or None if it does."""
        if not self.binds(incident_id, proposal):
            return f"approval {self.approval_id} is for a different incident or proposal"
        if self.status != "approved":
            return f"approval {self.approval_id} is {self.status}"
        if self.expired(now):
            return f"approval {self.approval_id} expired at {self.expires_at:%H:%M:%S} UTC"
        return None


def approval_id(incident_id: str, proposal: RemediationProposal) -> str:
    return f"apr-{incident_id}-v{proposal.version}"


def new_approval(
    incident_id: str,
    proposal: RemediationProposal,
    now: datetime,
    ttl: timedelta,
    request: dict[str, Any] | None = None,
) -> Approval:
    return Approval(
        request=request or {},
        approval_id=approval_id(incident_id, proposal),
        incident_id=incident_id,
        action=proposal.action,
        params=proposal.params,
        proposal_version=proposal.version,
        status="pending",
        created_at=now,
        expires_at=now + ttl,
    )


def decide(approval: Approval, decision: ApprovalDecision, now: datetime) -> Approval:
    """Apply a person's decision. Too late means `expired`, whatever was decided. A record that is
    no longer pending keeps its status (a step run again after a crash decides nothing twice)."""
    if approval.status != "pending":
        return approval
    status = "expired" if approval.expired(now) else DECIDED[decision.decision]
    return approval.model_copy(
        update={
            "status": status,
            "decided_at": now,
            "decided_by": decision.by,
            "comment": decision.comment or None,
        }
    )


class Approvals(Protocol):
    def open(self, approval: Approval) -> Approval:
        """Store a new pending approval, or return the one already stored under its id."""
        ...

    def get(self, approval_id: str) -> Approval | None: ...

    def save(self, approval: Approval) -> None: ...

    def pending(self, now: datetime) -> list[Approval]:
        """Approvals still waiting for a decision and not yet expired, oldest first."""
        ...


class PostgresApprovals:
    def __init__(self, connections: ConnectionPool[Connection[DictRow]]) -> None:
        self.connections = connections

    def open(self, approval: Approval) -> Approval:
        with self.connections.connection() as conn:
            conn.execute(
                "INSERT INTO approvals (approval_id, incident_id, action, params, "
                "proposal_version, status, created_at, expires_at, request) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (approval_id) DO NOTHING",
                (
                    approval.approval_id,
                    approval.incident_id,
                    approval.action,
                    Jsonb(approval.params),
                    approval.proposal_version,
                    approval.status,
                    approval.created_at,
                    approval.expires_at,
                    Jsonb(approval.request),
                ),
            )
        stored = self.get(approval.approval_id)
        if stored is None:
            raise RuntimeError(f"approval {approval.approval_id} was not stored")
        return stored

    def get(self, approval_id: str) -> Approval | None:
        with self.connections.connection() as conn:
            row = conn.execute(
                "SELECT * FROM approvals WHERE approval_id = %s", (approval_id,)
            ).fetchone()
        return None if row is None else Approval(**row)

    def save(self, approval: Approval) -> None:
        with self.connections.connection() as conn:
            conn.execute(
                "UPDATE approvals SET status = %s, decided_at = %s, decided_by = %s, comment = %s "
                "WHERE approval_id = %s",
                (
                    approval.status,
                    approval.decided_at,
                    approval.decided_by,
                    approval.comment,
                    approval.approval_id,
                ),
            )

    def pending(self, now: datetime) -> list[Approval]:
        with self.connections.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM approvals WHERE status = 'pending' AND expires_at > %s "
                "ORDER BY created_at",
                (now,),
            ).fetchall()
        return [Approval(**row) for row in rows]


class MemoryApprovals:
    """For tests and dry runs that have no database."""

    def __init__(self) -> None:
        self.rows: dict[str, Approval] = {}

    def open(self, approval: Approval) -> Approval:
        return self.rows.setdefault(approval.approval_id, approval)

    def get(self, approval_id: str) -> Approval | None:
        return self.rows.get(approval_id)

    def save(self, approval: Approval) -> None:
        self.rows[approval.approval_id] = approval

    def pending(self, now: datetime) -> list[Approval]:
        waiting = [a for a in self.rows.values() if a.status == "pending" and not a.expired(now)]
        return sorted(waiting, key=lambda a: a.created_at)


def setup(conn: Connection[Any]) -> None:
    conn.execute(DDL)

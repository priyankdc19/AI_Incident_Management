"""Approval records: bound to incident, action, parameters and version; they expire; a decided
record is never decided again. The Postgres store runs in a throwaway schema."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from psycopg import Connection
from psycopg.rows import DictRow
from psycopg_pool import ConnectionPool

from incidentpilot.harness import approvals as records
from incidentpilot.harness.approvals import (
    Approval,
    PostgresApprovals,
    approval_id,
    decide,
    new_approval,
)
from incidentpilot.workflow.checkpoint import pool
from incidentpilot.workflow.settings import WorkflowSettings
from incidentpilot.workflow.state import ApprovalDecision, RemediationProposal

NOW = datetime(2026, 12, 27, 9, 0, tzinfo=UTC)
TTL = timedelta(minutes=15)
PROPOSAL = RemediationProposal(
    action="set_db_pool_size", params={"pool_size": 20}, risk="low", expected_effect="waits drop"
)


def _decision(decision: str = "approve", for_id: str = "apr-inc-1-v1") -> ApprovalDecision:
    return ApprovalDecision.model_validate(
        {"approval_id": for_id, "decision": decision, "by": "alice", "comment": "ok"}
    )


def _approved() -> Approval:
    return decide(new_approval("inc-1", PROPOSAL, NOW, TTL), _decision(), NOW)


def test_a_new_approval_is_pending_bound_and_expires_after_the_ttl() -> None:
    approval = new_approval("inc-1", PROPOSAL, NOW, TTL)
    assert approval.approval_id == approval_id("inc-1", PROPOSAL) == "apr-inc-1-v1"
    assert approval.status == "pending" and approval.expires_at == NOW + TTL
    assert approval.binds("inc-1", PROPOSAL)


@pytest.mark.parametrize(
    ("decision", "status"),
    [("approve", "approved"), ("reject", "rejected"), ("request_revision", "revision_requested")],
)
def test_a_decision_in_time_sets_its_status_and_who(decision: str, status: str) -> None:
    decided = decide(new_approval("inc-1", PROPOSAL, NOW, TTL), _decision(decision), NOW)
    assert decided.status == status
    assert (decided.decided_by, decided.decided_at, decided.comment) == ("alice", NOW, "ok")


def test_a_decision_at_or_after_the_expiry_expires_the_approval() -> None:
    late = decide(new_approval("inc-1", PROPOSAL, NOW, TTL), _decision(), NOW + TTL)
    assert late.status == "expired"


def test_a_decided_approval_is_never_decided_again() -> None:
    approved = _approved()
    assert decide(approved, _decision("reject"), NOW) == approved


@pytest.mark.parametrize(
    ("incident", "proposal"),
    [
        ("inc-2", PROPOSAL),
        ("inc-1", PROPOSAL.model_copy(update={"params": {"pool_size": 40}})),
        ("inc-1", PROPOSAL.model_copy(update={"action": "set_worker_concurrency"})),
        ("inc-1", PROPOSAL.model_copy(update={"version": 2})),
    ],
)
def test_an_approval_allows_only_the_exact_proposal(
    incident: str, proposal: RemediationProposal
) -> None:
    problem = _approved().problem(incident, proposal, NOW)
    assert problem == "approval apr-inc-1-v1 is for a different incident or proposal"


def test_an_approval_allows_only_while_approved_and_unexpired() -> None:
    approved = _approved()
    assert approved.problem("inc-1", PROPOSAL, NOW + TTL - timedelta(seconds=1)) is None
    assert "expired at 09:15:00 UTC" in str(approved.problem("inc-1", PROPOSAL, NOW + TTL))
    rejected = decide(new_approval("inc-1", PROPOSAL, NOW, TTL), _decision("reject"), NOW)
    assert rejected.problem("inc-1", PROPOSAL, NOW) == "approval apr-inc-1-v1 is rejected"


Pool = ConnectionPool[Connection[DictRow]]


@pytest.fixture
def connections(postgres_settings: WorkflowSettings) -> Iterator[Pool]:
    connections = pool(postgres_settings, size=2)
    with connections.connection() as conn:
        records.setup(conn)
    yield connections
    connections.close()


def test_the_postgres_store_opens_once_and_keeps_decisions(connections: Pool) -> None:
    store = PostgresApprovals(connections)
    opened = store.open(new_approval("inc-1", PROPOSAL, NOW, TTL))
    again = store.open(new_approval("inc-1", PROPOSAL, NOW + timedelta(minutes=5), TTL))
    assert again == opened and opened.params == {"pool_size": 20}
    store.save(decide(opened, _decision(), NOW))
    stored = store.get("apr-inc-1-v1")
    assert stored is not None and stored.status == "approved" and stored.decided_by == "alice"
    assert stored.expires_at == NOW + TTL
    assert store.get("apr-unknown") is None

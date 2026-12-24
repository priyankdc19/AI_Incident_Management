"""Long-term memory: a verified, approved resolution of a live incident, kept in Postgres and
indexed in Qdrant as `verified_resolution` so later investigations can find it (SPEC 5.6).

IMPORTANT: evaluation runs never write here. A resolution is stored only for a live incident,
with `long_term_memory_writes` on, an approved proposal, and a recovery that was observed.
"""

from collections.abc import Callable
from typing import Any

from psycopg import Connection
from psycopg.rows import DictRow
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from incidentpilot.knowledge.documents import Chunk
from incidentpilot.knowledge.runbooks import ALERTS
from incidentpilot.knowledge.store import QdrantStore, StoredPoint
from incidentpilot.workflow.state import IncidentState, TimelineEvent

DDL = """
CREATE TABLE IF NOT EXISTS resolutions (
    incident_id text PRIMARY KEY,
    stored_at timestamptz NOT NULL DEFAULT now(),
    alert text NOT NULL,
    service text NOT NULL,
    root_cause text NOT NULL,
    action text NOT NULL,
    params jsonb NOT NULL,
    text text NOT NULL
)
"""


def skip_reason(state: IncidentState, enabled: bool) -> str | None:
    """Why this incident must not be remembered, or None if it may."""
    if not enabled:
        return "long-term memory writes are off"
    if state.source != "live":
        return "only live incidents are remembered"
    if state.outcome != "resolved":
        return f"outcome is {state.outcome}, not resolved"
    if state.approval_status != "approved":
        return f"approval is {state.approval_status}, not approved"
    if state.verification is None or not state.verification.observed:
        return "recovery was not observed"
    return None


def resolution_text(state: IncidentState) -> str:
    """What a later investigation should find: what was seen, the cause, the fix and its effect."""
    if state.diagnosis is None or state.proposal is None or state.verification is None:
        raise ValueError("a resolution needs a diagnosis, a proposal and a verification")
    facts = "; ".join(f.statement for f in state.diagnosis.confirmed_facts)
    return (
        f"Resolved incident: {state.alert.name} on {state.alert.service}. "
        f"Seen: {facts}. Cause: {state.diagnosis.root_cause} "
        f"Fix: {state.proposal.action} {state.proposal.params}. "
        f"After the fix: {state.verification.summary}"
    )


def chunk(incident_id: str, alert: str, service: str, text: str) -> Chunk:
    info = ALERTS[alert]
    return Chunk(
        chunk_id=f"resolution-{incident_id}#0",
        doc_id=f"resolution-{incident_id}",
        source_type="verified_resolution",
        split="live",
        title=f"Verified resolution of {alert}",
        text=text,
        alert=alert,
        service=service,
        category=info.category,
        severity=info.severity,
    )


def setup(conn: Connection[Any]) -> None:
    conn.execute(DDL)


def stored_chunks(conn: Connection[Any]) -> list[Chunk]:
    """Every stored resolution, so a full index rebuild keeps them."""
    rows = conn.execute("SELECT incident_id, alert, service, text FROM resolutions").fetchall()
    return [chunk(r["incident_id"], r["alert"], r["service"], r["text"]) for r in rows]


class LongTermMemory:
    """The workflow's `remember` step, after the report."""

    def __init__(
        self,
        connections: ConnectionPool[Connection[DictRow]],
        store: QdrantStore,
        embed: Callable[[str], list[float]],
        enabled: bool,
    ) -> None:
        self.connections, self.store, self.embed, self.enabled = connections, store, embed, enabled

    def __call__(self, state: IncidentState) -> dict[str, Any]:
        reason = skip_reason(state, self.enabled)
        if reason is not None:
            return {"timeline": [TimelineEvent(node="remember", note=f"not stored: {reason}")]}
        text = resolution_text(state)
        diagnosis, proposal = state.diagnosis, state.proposal
        if diagnosis is None or proposal is None:
            raise ValueError("a resolution needs a diagnosis and a proposal")
        with self.connections.connection() as conn:
            conn.execute(
                "INSERT INTO resolutions (incident_id, alert, service, root_cause, action, params, "
                "text) VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (incident_id) DO NOTHING",
                (
                    state.incident_id,
                    state.alert.name,
                    state.alert.service,
                    diagnosis.root_cause,
                    proposal.action,
                    Jsonb(proposal.params),
                    text,
                ),
            )
        stored = chunk(state.incident_id, state.alert.name, state.alert.service, text)
        point = StoredPoint(
            chunk_id=stored.chunk_id, vector=self.embed(stored.text), payload=stored.model_dump()
        )
        self.store.upsert([point])
        note = f"stored as {stored.doc_id}"
        return {"timeline": [TimelineEvent(node="remember", note=note)]}

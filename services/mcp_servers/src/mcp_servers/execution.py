"""Running an approved action: the remediation server's own lock (decision 18 for the targets).

The server checks the approval token itself (`incident_catalog.approval_token`): valid signature,
not expired, and exactly the action and parameters that were approved. It then claims the approval
id in the `executions` ledger before calling anything; the id is the idempotency key, so a
replayed token returns the first result and runs nothing. Actions go only to the demo admin API or
the fault controller's narrow restart endpoint; this server has no Docker access.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Protocol

import httpx
import psycopg
from incident_catalog import Proposal, Target, request_for
from incident_catalog.approval_token import InvalidTokenError, verify
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from mcp_servers.models import ErrorCode, ToolFailureError
from mcp_servers.settings import Settings

LEDGER_DDL = """
CREATE TABLE IF NOT EXISTS executions (
    approval_id text PRIMARY KEY,
    action text NOT NULL,
    params jsonb NOT NULL,
    claimed_at timestamptz NOT NULL DEFAULT now(),
    result jsonb
)
"""


class Execution(BaseModel):
    approval_id: str
    action: str
    params: dict[str, Any]
    # whether the target accepted the change (a 2xx answer)
    succeeded: bool
    status_code: int
    response: dict[str, Any]
    # true when this approval had already been used: nothing was run this time
    replayed: bool = False


class Ledger(Protocol):
    def claim(self, approval_id: str, action: str, params: dict[str, Any]) -> bool:
        """True if this call claimed the approval; False if it was claimed before."""
        ...

    def result(self, approval_id: str) -> dict[str, Any] | None: ...

    def finish(self, approval_id: str, result: dict[str, Any]) -> None: ...


class PostgresLedger:
    """The `executions` table in IncidentPilot's `workflow` schema."""

    def __init__(self, conninfo: str) -> None:
        self.conninfo = conninfo
        with psycopg.connect(conninfo, autocommit=True) as conn:
            conn.execute(LEDGER_DDL)

    def claim(self, approval_id: str, action: str, params: dict[str, Any]) -> bool:
        with psycopg.connect(self.conninfo, autocommit=True) as conn:
            row = conn.execute(
                "INSERT INTO executions (approval_id, action, params) VALUES (%s, %s, %s) "
                "ON CONFLICT (approval_id) DO NOTHING RETURNING approval_id",
                (approval_id, action, Jsonb(params)),
            ).fetchone()
        return row is not None

    def result(self, approval_id: str) -> dict[str, Any] | None:
        with psycopg.connect(self.conninfo, autocommit=True, row_factory=dict_row) as conn:
            row = conn.execute(
                "SELECT result FROM executions WHERE approval_id = %s", (approval_id,)
            ).fetchone()
        return None if row is None else row["result"]

    def finish(self, approval_id: str, result: dict[str, Any]) -> None:
        with psycopg.connect(self.conninfo, autocommit=True) as conn:
            conn.execute(
                "UPDATE executions SET result = %s WHERE approval_id = %s",
                (Jsonb(result), approval_id),
            )


def _refuse(message: str) -> ToolFailureError:
    return ToolFailureError(ErrorCode.REFUSED, f"{message}; nothing was executed")


class Executor:
    def __init__(
        self,
        key: str,
        ledger: Ledger,
        admin: httpx.Client,
        ops: httpx.Client,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.key, self.ledger, self.clock = key, ledger, clock
        self.clients = {Target.ADMIN_API: admin, Target.RESTART_ENDPOINT: ops}

    @classmethod
    def from_settings(cls, settings: Settings) -> "Executor":
        timeout = settings.execute_timeout_s
        admin = httpx.Client(
            base_url=settings.demo_admin_url,
            headers={
                "X-Admin-Key": settings.demo_admin_api_key.get_secret_value(),
                "X-Actor": "incidentpilot-remediation",
            },
            timeout=timeout,
        )
        ops = httpx.Client(
            base_url=settings.fault_controller_url,
            headers={"X-API-Key": settings.sandbox_ops_api_key.get_secret_value()},
            timeout=timeout,
        )
        ledger = PostgresLedger(settings.ledger_conninfo())
        return cls(settings.approval_signing_key.get_secret_value(), ledger, admin, ops)

    def execute(self, proposal: Proposal, token: str) -> Execution:
        if not self.key:
            raise _refuse("approval tokens cannot be verified: no signing key is configured")
        try:
            grant = verify(token, self.key, self.clock())
        except InvalidTokenError as exc:
            raise _refuse(str(exc)) from exc
        if not grant.allows(proposal.action, proposal.params):
            raise _refuse("the approval token is for a different action or parameters")
        request = request_for(proposal)
        if request is None:
            raise _refuse(f"{proposal.action} has nothing to execute")
        if not self.ledger.claim(grant.approval_id, proposal.action, proposal.params):
            first = self.ledger.result(grant.approval_id)
            if first is None:
                raise _refuse(f"approval {grant.approval_id} is being executed already")
            return Execution(**{**first, "replayed": True})
        client = self.clients[request.target]
        try:
            response = client.request(request.method, request.path, json=request.body)
            status_code, body = response.status_code, _body(response)
        except httpx.HTTPError as exc:
            # the change may or may not have happened: recorded, never tried again
            status_code, body = 0, {"error": f"the target did not answer: {type(exc).__name__}"}
        execution = Execution(
            approval_id=grant.approval_id,
            action=proposal.action,
            params=proposal.params,
            succeeded=200 <= status_code < 300,
            status_code=status_code,
            response=body,
        )
        self.ledger.finish(grant.approval_id, execution.model_dump())
        return execution


def _body(response: httpx.Response) -> dict[str, Any]:
    try:
        data = response.json()
    except ValueError:
        return {"text": response.text[:500]}
    return data if isinstance(data, dict) else {"data": data}

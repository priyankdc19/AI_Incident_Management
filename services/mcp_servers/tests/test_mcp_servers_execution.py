"""The remediation server's own lock: it runs an action only with a valid approval token for
exactly that action, sends it only to the admin API or the restart endpoint, and runs each
approval at most once. HTTP targets are fakes that record what they were sent."""

import asyncio
import json
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import psycopg
import pytest
from incident_catalog import Proposal
from incident_catalog.approval_token import Grant, sign
from mcp import Client
from psycopg import sql
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from mcp_servers.execution import Execution, Executor, Ledger, PostgresLedger
from mcp_servers.models import ToolFailureError
from mcp_servers.servers import build
from mcp_servers.settings import Settings
from mcp_servers.sources.replay import ReplaySource

KEY = "test-signing-key"
NOW = datetime(2026, 12, 27, 9, 0, tzinfo=UTC)
POOL = Proposal(action="set_db_pool_size", params={"pool_size": 20})
RESTART = Proposal(action="restart_service", params={"service": "api"})


def _grant(proposal: Proposal, approval_id: str = "apr-inc-1-v1") -> Grant:
    return Grant(
        approval_id=approval_id,
        incident_id="inc-1",
        action=proposal.action,
        params=proposal.params,
        proposal_version=1,
        expires_at=(NOW + timedelta(minutes=15)).isoformat(),
    )


class MemoryLedger:
    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any] | None] = {}

    def claim(self, approval_id: str, action: str, params: dict[str, Any]) -> bool:
        if approval_id in self.rows:
            return False
        self.rows[approval_id] = None
        return True

    def result(self, approval_id: str) -> dict[str, Any] | None:
        return self.rows.get(approval_id)

    def finish(self, approval_id: str, result: dict[str, Any]) -> None:
        self.rows[approval_id] = result


class Target:
    """A fake HTTP target that records each request."""

    def __init__(self, status: int = 200) -> None:
        self.status = status
        self.seen: list[httpx.Request] = []

    def client(self, base: str) -> httpx.Client:
        def handle(request: httpx.Request) -> httpx.Response:
            self.seen.append(request)
            return httpx.Response(self.status, json={"applied": True})

        return httpx.Client(base_url=base, transport=httpx.MockTransport(handle))


def _executor(
    admin: Target, ops: Target, ledger: Ledger | None = None, at: datetime = NOW
) -> Executor:
    return Executor(
        KEY,
        ledger or MemoryLedger(),
        admin.client("http://demo-api:8001"),
        ops.client("http://fault-controller:8002"),
        lambda: at,
    )


def test_a_valid_token_runs_the_action_on_the_admin_api() -> None:
    admin, ops = Target(), Target()
    result = _executor(admin, ops).execute(POOL, sign(_grant(POOL), KEY))
    assert result == Execution(
        approval_id="apr-inc-1-v1",
        action="set_db_pool_size",
        params={"pool_size": 20},
        succeeded=True,
        status_code=200,
        response={"applied": True},
    )
    [request] = admin.seen
    assert (request.method, request.url.path) == ("PUT", "/admin/config/db-pool")
    assert json.loads(request.content) == {"pool_size": 20}
    assert ops.seen == []


def test_a_restart_goes_only_to_the_narrow_restart_endpoint() -> None:
    admin, ops = Target(), Target()
    _executor(admin, ops).execute(RESTART, sign(_grant(RESTART), KEY))
    [request] = ops.seen
    assert (request.method, request.url.path) == ("POST", "/ops/restart/api")
    assert admin.seen == []


def test_a_used_token_returns_the_first_result_and_runs_nothing() -> None:
    admin, ops, ledger = Target(), Target(), MemoryLedger()
    token = sign(_grant(POOL), KEY)
    first = _executor(admin, ops, ledger).execute(POOL, token)
    again = _executor(admin, ops, ledger).execute(POOL, token)
    assert len(admin.seen) == 1
    assert again == first.model_copy(update={"replayed": True})


def test_an_approval_still_running_is_not_started_twice() -> None:
    admin, ops, ledger = Target(), Target(), MemoryLedger()
    ledger.claim("apr-inc-1-v1", POOL.action, POOL.params)
    with pytest.raises(ToolFailureError, match="being executed already"):
        _executor(admin, ops, ledger).execute(POOL, sign(_grant(POOL), KEY))
    assert admin.seen == []


@pytest.mark.parametrize(
    ("token", "message"),
    [
        (sign(_grant(POOL), "another-key"), "signature is not valid"),
        (sign(replace(_grant(POOL), expires_at=NOW.isoformat()), KEY), "expired"),
        (
            sign(_grant(Proposal(action="set_db_pool_size", params={"pool_size": 50})), KEY),
            "different",
        ),
        (sign(_grant(RESTART), KEY), "different action"),
        ("x" * 40, "malformed"),
    ],
)
def test_a_bad_token_runs_nothing(token: str, message: str) -> None:
    admin, ops, ledger = Target(), Target(), MemoryLedger()
    with pytest.raises(ToolFailureError, match=message) as error:
        _executor(admin, ops, ledger).execute(POOL, token)
    assert error.value.code.value == "refused"
    assert error.value.message.endswith("; nothing was executed")
    assert admin.seen == [] and ops.seen == [] and ledger.rows == {}


def test_no_signing_key_means_nothing_runs() -> None:
    admin, ops = Target(), Target()
    executor = Executor("", MemoryLedger(), admin.client("http://a"), ops.client("http://o"))
    with pytest.raises(ToolFailureError, match="no signing key"):
        executor.execute(POOL, sign(_grant(POOL), KEY))
    assert admin.seen == []


def test_a_refused_change_is_recorded_and_never_tried_again() -> None:
    admin, ops, ledger = Target(status=409), Target(), MemoryLedger()
    token = sign(_grant(POOL), KEY)
    first = _executor(admin, ops, ledger).execute(POOL, token)
    assert not first.succeeded and first.status_code == 409
    assert _executor(admin, ops, ledger).execute(POOL, token).replayed
    assert len(admin.seen) == 1


def test_execute_action_over_mcp_returns_the_structured_result(bundle: Path) -> None:
    admin, ops = Target(), Target()
    servers = build(ReplaySource(bundle), 10, _executor(admin, ops))
    args = {"action": POOL.action, "params": POOL.params, "approval_token": sign(_grant(POOL), KEY)}

    async def run() -> Any:
        async with Client(servers["remediation"]) as client:
            return await client.call_tool("execute_action", args)

    result = asyncio.run(run())
    assert not result.is_error
    assert result.structured_content["succeeded"] is True
    assert result.structured_content["approval_id"] == "apr-inc-1-v1"


class _Admin(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    postgres_user: str = "incidentpilot"
    postgres_password: SecretStr = SecretStr("")


@pytest.fixture
def ledger_conninfo() -> Iterator[str]:
    """A throwaway schema in IncidentPilot's database, dropped afterwards."""
    admin, schema = _Admin(), f"ledger_test_{uuid4().hex[:8]}"
    settings = Settings(
        _env_file=None,
        incidentpilot_db_user=admin.postgres_user,
        incidentpilot_db_password=admin.postgres_password,
        workflow_schema=schema,
    )
    with psycopg.connect(settings.ledger_conninfo(), autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        yield settings.ledger_conninfo()
        conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def test_the_postgres_ledger_claims_each_approval_once(ledger_conninfo: str) -> None:
    admin, ops = Target(), Target()
    ledger = PostgresLedger(ledger_conninfo)
    token = sign(_grant(POOL), KEY)
    first = _executor(admin, ops, ledger).execute(POOL, token)
    again = _executor(admin, ops, PostgresLedger(ledger_conninfo)).execute(POOL, token)
    assert first.succeeded and again.replayed and len(admin.seen) == 1
    assert ledger.result("apr-inc-1-v1") == first.model_dump()

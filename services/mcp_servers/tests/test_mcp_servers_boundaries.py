"""What the remediation server can reach (6.3b): only the two allowlisted services can be
restarted, it has no Docker access, and the demo app refuses to end a session that blocks
nothing. The first tests run offline; the `stack` ones check the running containers."""

import ast
import asyncio
import json
import re
import subprocess
import tomllib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
from incident_catalog import Proposal, Target
from incident_catalog.approval_token import Grant, sign
from mcp import Client
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from mcp_servers.execution import Executor
from mcp_servers.servers import build
from mcp_servers.settings import Settings
from mcp_servers.sources.replay import ReplaySource

ROOT = Path(__file__).parents[3]
COMPOSE = ROOT / "infra" / "docker-compose.yml"
PACKAGE = ROOT / "services" / "mcp_servers"
CONTAINER = "incidentpilot-mcp-servers-1"
KEY = "test-signing-key"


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


def _token(action: str, params: dict[str, Any], key: str = KEY) -> str:
    expires = datetime.now(UTC) + timedelta(minutes=5)
    grant = Grant("apr-test-v1", "inc-test", action, params, 1, expires.isoformat())
    return sign(grant, key)


@pytest.mark.parametrize(
    "service", ["postgres", "fault-controller", "mcp-servers", "demo-api", "api/../../faults"]
)
def test_a_valid_token_cannot_restart_a_service_outside_the_allowlist(
    bundle: Path, service: str
) -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200)

    transport = httpx.MockTransport(handle)
    executor = Executor(
        KEY,
        MemoryLedger(),
        httpx.Client(base_url="http://demo-api:8001", transport=transport),
        httpx.Client(base_url="http://fault-controller:8002", transport=transport),
    )
    params = {"service": service}
    args = {
        "action": "restart_service",
        "params": params,
        "approval_token": _token("restart_service", params),
    }

    async def run() -> Any:
        async with Client(build(ReplaySource(bundle), 10, executor)["remediation"]) as client:
            return await client.call_tool("execute_action", args)

    result = asyncio.run(run())
    # the catalog allows only api and worker, so the parameters are refused before the token
    assert result.is_error
    assert '"code":"invalid_input"' in result.content[0].text
    assert seen == []


def _services() -> dict[str, str]:
    """Each compose service's block of text, by name."""
    text = COMPOSE.read_text(encoding="utf-8")
    body = text[text.index("\nservices:\n") :]
    body = body[: body.index("\nvolumes:\n")] if "\nvolumes:\n" in body else body
    parts = re.split(r"\n  ([a-z0-9-]+):\n", body)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def test_only_the_fault_controller_mounts_the_docker_socket() -> None:
    services = _services()
    assert "mcp-servers" in services and "fault-controller" in services
    with_socket = {name for name, block in services.items() if "docker.sock" in block}
    assert with_socket == {"fault-controller"}
    for name, block in services.items():
        assert "privileged" not in block, name
        assert "pid: host" not in block and "network_mode: host" not in block, name


def test_the_remediation_server_has_no_docker_client_or_shell() -> None:
    project = tomllib.loads((PACKAGE / "pyproject.toml").read_text(encoding="utf-8"))
    dependencies = " ".join(project["project"]["dependencies"])
    assert "docker" not in dependencies
    for path in (PACKAGE / "src").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        imported = {
            alias.name.split(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.Import | ast.ImportFrom)
            for alias in (
                node.names if isinstance(node, ast.Import) else [ast.alias(node.module or "")]
            )
        }
        assert not imported & {"docker", "subprocess"}, path


def _docker(*args: str) -> str:
    command = ["docker", *args]
    return subprocess.run(  # noqa: S603 - fixed docker command
        command, capture_output=True, check=True, timeout=30, text=True
    ).stdout


@pytest.mark.stack
def test_the_running_remediation_server_has_no_docker_access() -> None:
    info: dict[str, Any] = json.loads(_docker("container", "inspect", CONTAINER))[0]
    assert not info["HostConfig"]["Privileged"]
    assert all("docker.sock" not in mount["Source"] for mount in info["Mounts"])
    probe = (
        "import importlib.util, os; "
        "print(importlib.util.find_spec('docker') is None, os.path.exists('/var/run/docker.sock'))"
    )
    assert _docker("exec", CONTAINER, "python", "-c", probe).split() == ["True", "False"]


@pytest.mark.stack
def test_the_executor_sends_each_key_only_to_its_own_target() -> None:
    executor = Executor.from_settings(Settings())
    admin, ops = executor.clients[Target.ADMIN_API], executor.clients[Target.RESTART_ENDPOINT]
    assert "x-admin-key" in admin.headers and "x-api-key" not in admin.headers
    assert "x-api-key" in ops.headers and "x-admin-key" not in ops.headers
    assert ops.base_url.port == 8002


class _Reporting(BaseSettings):
    """The non-superuser role a real blocking session uses (the reporting batch)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    reporting_db_user: str = "reporting"
    reporting_db_password: SecretStr = SecretStr("")


@pytest.mark.stack
def test_the_demo_app_refuses_to_end_a_session_that_blocks_nothing() -> None:
    """An idle session of the reporting role, a valid token, the real demo admin API: refused
    because the session blocks nothing, and it is still open afterwards."""
    settings, reporting = Settings(), _Reporting()
    executor = Executor(
        KEY,
        MemoryLedger(),
        httpx.Client(
            base_url=settings.demo_admin_url,
            headers={
                "X-Admin-Key": settings.demo_admin_api_key.get_secret_value(),
                "X-Actor": "test-suite",
            },
        ),
        httpx.Client(base_url="http://127.0.0.1:9"),  # a restart must not be needed here
    )
    with psycopg.connect(
        host=settings.postgres_host,
        port=settings.postgres_port,
        dbname="demo_app",
        user=reporting.reporting_db_user,
        password=reporting.reporting_db_password.get_secret_value(),
        application_name="test-suite",
        autocommit=True,
    ) as session:
        pid = session.info.backend_pid
        proposal = Proposal(action="terminate_blocking_session", params={"pid": pid})
        result = executor.execute(proposal, _token(proposal.action, proposal.params))
        assert not result.succeeded and result.status_code == 409
        assert "not a terminable blocking session" in str(result.response)
        assert session.execute("SELECT 1").fetchone() == (1,)

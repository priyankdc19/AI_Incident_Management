"""Shared fixtures: a throwaway Postgres schema for workflow, API and memory tests."""

from collections.abc import Iterator
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from psycopg import Connection, sql
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from incidentpilot.workflow.settings import WorkflowSettings

if TYPE_CHECKING:
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter


class _Admin(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    postgres_user: str = "incidentpilot"
    postgres_password: SecretStr = SecretStr("")


@pytest.fixture
def postgres_settings() -> Iterator[WorkflowSettings]:
    """A throwaway schema on the real Postgres, dropped afterwards."""
    admin = _Admin()
    settings = WorkflowSettings(
        incidentpilot_db_user=admin.postgres_user,
        incidentpilot_db_password=admin.postgres_password,
        workflow_schema=f"workflow_test_{uuid4().hex[:8]}",
    )
    schema = sql.Identifier(settings.workflow_schema)
    with Connection.connect(settings.conninfo(), autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        yield settings
        conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))


@pytest.fixture(autouse=True)
def _no_langfuse_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Langfuse keys in the shell must not reach a test: tests never send traces."""
    for name in (
        "LANGFUSE_PUBLIC_KEY",
        "LANGFUSE_SECRET_KEY",
        "LANGFUSE_BASE_URL",
        "LANGFUSE_TRACING",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def spans() -> Iterator["InMemorySpanExporter"]:
    """Tracing on, into memory instead of Langfuse. A new public key per test: Langfuse keeps one
    client per key and would otherwise ignore this test's recorder."""
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from incidentpilot import tracing

    exporter = InMemorySpanExporter()
    settings = tracing.TracingSettings(
        _env_file=None,
        langfuse_public_key=f"test-{uuid4().hex}",
        langfuse_secret_key=SecretStr("sk-lf-test"),
        langfuse_base_url="http://127.0.0.1:9",
    )
    assert tracing.configure(settings, exporter)
    yield exporter
    tracing.disable()

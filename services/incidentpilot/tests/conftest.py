"""Shared fixtures: a throwaway Postgres schema for workflow, API and memory tests."""

from collections.abc import Iterator
from uuid import uuid4

import pytest
from psycopg import Connection, sql
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from incidentpilot.workflow.settings import WorkflowSettings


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

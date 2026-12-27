"""Configuration from the environment (`.env` locally, compose in the container)."""

from pathlib import Path
from typing import Literal

import psycopg
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # live: the running stack; replay: one recorded bundle (named and logged as replay)
    mcp_source: Literal["live", "replay"] = "live"
    mcp_bundle_dir: Path | None = None
    mcp_host: str = "127.0.0.1"
    mcp_port: int = 8010
    tool_timeout_s: float = 10.0
    source_timeout_s: float = 8.0

    prometheus_url: str = "http://127.0.0.1:9090"
    loki_url: str = "http://127.0.0.1:3100"
    demo_admin_url: str = "http://127.0.0.1:8001"
    demo_admin_api_key: SecretStr = SecretStr("")

    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5432
    demo_db_name: str = "demo_app"
    incidentpilot_db_user: str = "incidentpilot_app"
    incidentpilot_db_password: SecretStr = SecretStr("")
    incidentpilot_db_name: str = "incidentpilot"
    workflow_schema: str = "workflow"

    # Execution (Phase 6): the approval token key and the narrow restart endpoint (decision 18)
    approval_signing_key: SecretStr = SecretStr("")
    execute_timeout_s: float = 30.0
    fault_controller_url: str = "http://127.0.0.1:8002"
    sandbox_ops_api_key: SecretStr = SecretStr("")

    def ledger_conninfo(self) -> str:
        """IncidentPilot's own database and schema, where the executions ledger lives."""
        return psycopg.conninfo.make_conninfo(
            host=self.postgres_host,
            port=self.postgres_port,
            dbname=self.incidentpilot_db_name,
            user=self.incidentpilot_db_user,
            password=self.incidentpilot_db_password.get_secret_value(),
            options=f"-c search_path={self.workflow_schema}",
            connect_timeout=int(self.source_timeout_s),
        )

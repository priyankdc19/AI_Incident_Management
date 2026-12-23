"""Configuration from the environment (`.env` locally, compose in the container)."""

from pathlib import Path
from typing import Literal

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

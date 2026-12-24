"""Workflow settings, read from environment variables (see `.env.example`)."""

from psycopg.conninfo import make_conninfo
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class WorkflowSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Extra investigation rounds the diagnosis may ask for before it must decide.
    max_investigation_loops: int = Field(default=2, ge=0)
    # Below this diagnosis confidence the incident goes to a person instead of a proposal.
    # A starting value; Phase 7 tunes it on the validation split.
    escalation_confidence: float = Field(default=0.6, ge=0.0, le=1.0)
    # One investigation round: model turns and tool calls.
    # Phase 6's harness adds the per-incident limits.
    investigation_max_turns: int = Field(default=8, ge=1)
    investigation_max_tool_calls: int = Field(default=10, ge=1)
    # Long-term memory writes; the evaluation runner always turns them off (Phase 7).
    long_term_memory_writes: bool = True
    mcp_base_url: str = "http://127.0.0.1:8010"
    api_host: str = "127.0.0.1"
    api_port: int = 8000

    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5432
    incidentpilot_db_name: str = "incidentpilot"
    incidentpilot_db_user: str = "incidentpilot_app"
    incidentpilot_db_password: SecretStr = SecretStr("")
    workflow_schema: str = "workflow"

    def conninfo(self) -> str:
        """IncidentPilot's own login, with its schema first on the search path."""
        return make_conninfo(
            host=self.postgres_host,
            port=self.postgres_port,
            dbname=self.incidentpilot_db_name,
            user=self.incidentpilot_db_user,
            password=self.incidentpilot_db_password.get_secret_value(),
            options=f"-c search_path={self.workflow_schema}",
        )

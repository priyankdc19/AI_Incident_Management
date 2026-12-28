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
    investigation_max_turns: int = Field(default=8, ge=1)
    investigation_max_tool_calls: int = Field(default=10, ge=1)
    # Harness limits (Phase 6.1b): per incident, and per tool call.
    harness_max_steps: int = Field(default=15, ge=1)
    harness_max_tokens: int = Field(default=300_000, ge=1)
    harness_max_cost_usd: float = Field(default=0.05, gt=0)
    harness_tool_timeout_s: float = Field(default=12.0, gt=0)
    harness_tool_retries: int = Field(default=2, ge=0)
    harness_result_max_chars: int = Field(default=16_000, ge=1_000)
    approval_ttl_minutes: float = Field(default=15, gt=0)
    # verification waits for the incident's alert to stop firing before it judges (decision 63)
    verify_wait_s: float = Field(default=600.0, ge=0)
    verify_poll_s: float = Field(default=30.0, gt=0)
    # pauses (decision 51): how often the API looks for due ones, and how old an incident left
    # unfinished by a stop may be to continue by itself
    resume_poll_s: float = Field(default=30.0, gt=0)
    resume_max_age_hours: float = Field(default=24.0, gt=0)
    # signs approval tokens; the remediation server verifies them with the same key
    approval_signing_key: SecretStr = SecretStr("")
    # a restart can take longer than a read (the server allows 35 s)
    harness_execute_timeout_s: float = Field(default=40.0, gt=0)
    # Evaluation only: approve every proposal without a person. Honoured for replay incidents only,
    # audited as `eval:auto-approve`; a live incident always waits for a person.
    eval_auto_approve: bool = False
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
    audit_schema: str = "audit"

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

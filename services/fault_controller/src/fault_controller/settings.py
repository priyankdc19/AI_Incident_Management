"""Fault controller configuration from environment variables (see `.env.example`)."""

from typing import Self

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    fault_controller_api_key: SecretStr
    sandbox_ops_api_key: SecretStr

    # The Postgres admin account: used for setup and for faults inside the demo database.
    postgres_user: str
    postgres_password: SecretStr
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    demo_db_name: str = "demo_app"
    ground_truth_db_name: str = "incidentpilot"

    fault_controller_db_user: str = "fault_controller"
    fault_controller_db_password: SecretStr = SecretStr("")
    eval_runner_db_user: str = "eval_runner"
    eval_runner_db_password: SecretStr = SecretStr("")
    incidentpilot_db_user: str = "incidentpilot_app"
    incidentpilot_db_password: SecretStr = SecretStr("")
    # A plain (non-superuser) login in the demo database, used by faults that act like another
    # client of it. The admin API can only end sessions of non-superusers.
    reporting_db_user: str = "reporting"
    reporting_db_password: SecretStr = SecretStr("")

    # The demo app's healthy defaults (same variables the demo app reads).
    max_in_flight_requests: int = 32
    worker_concurrency: int = 2

    demo_api_url: str = "http://127.0.0.1:8001"
    fx_base_url: str = "http://127.0.0.1:8003"
    fx_stub_control_key: SecretStr = SecretStr("")

    docker_socket: str = "/var/run/docker.sock"
    compose_project: str = "incidentpilot"

    noise_min_interval_seconds: float = 60.0
    noise_max_interval_seconds: float = 240.0

    fault_auto_revert_seconds: float = 900.0
    auto_revert_check_seconds: float = 5.0

    fault_controller_host: str = "127.0.0.1"
    fault_controller_port: int = 8002

    @model_validator(mode="after")
    def _separate_keys(self) -> Self:
        fault_key = self.fault_controller_api_key.get_secret_value()
        ops_key = self.sandbox_ops_api_key.get_secret_value()
        if not fault_key or not ops_key or fault_key == ops_key:
            raise ValueError(
                "FAULT_CONTROLLER_API_KEY and SANDBOX_OPS_API_KEY must be set and differ"
            )
        return self

    def admin_url(self, database: str) -> URL:
        return URL.create(
            "postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=database,
        )

    def ground_truth_url(self) -> URL:
        return URL.create(
            "postgresql+psycopg",
            username=self.fault_controller_db_user,
            password=self.fault_controller_db_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.ground_truth_db_name,
        )

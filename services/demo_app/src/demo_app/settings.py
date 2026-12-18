"""Demo app configuration from environment variables (see `.env.example`)."""

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


class Settings(BaseSettings):
    """Startup settings. Pool size and worker concurrency are defaults; the admin API overrides."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    postgres_user: str
    postgres_password: SecretStr
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    demo_db_name: str = "demo_app"

    db_pool_size: int = 10
    db_pool_timeout: float = 5.0
    db_statement_timeout_ms: int = 10_000
    max_in_flight_requests: int = 32
    worker_concurrency: int = 2
    reconciliation_interval_seconds: float = 60.0
    config_refresh_seconds: float = 5.0

    fx_base_url: str = "http://127.0.0.1:8003"
    fx_timeout_seconds: float = 10.0

    demo_admin_api_key: SecretStr = SecretStr("")
    demo_api_host: str = "127.0.0.1"
    demo_api_port: int = 8001
    worker_metrics_host: str = "127.0.0.1"
    worker_metrics_port: int = 8004
    log_dir: str | None = None

    def database_url(self, database: str | None = None) -> URL:
        return URL.create(
            "postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=database or self.demo_db_name,
        )

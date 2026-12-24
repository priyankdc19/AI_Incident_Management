"""Knowledge settings from the environment (`.env.example`)."""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).parents[5]


class KnowledgeSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    qdrant_url: str = "http://localhost:6333"
    qdrant_collection: str = "knowledge"
    history_reports_dir: Path = ROOT / "datasets" / "output" / "history_reports"
    splits_file: Path = ROOT / "datasets" / "manifests" / "splits.json"

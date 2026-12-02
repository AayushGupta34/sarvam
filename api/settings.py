from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_DIR = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=REPO_DIR / ".env", extra="ignore")

    database_url: str = f"sqlite:///{(REPO_DIR / 'data' / 'ems.db').as_posix()}"
    data_dir: Path = REPO_DIR / "data"
    cors_origins: str = "http://localhost:3000"


settings = Settings()

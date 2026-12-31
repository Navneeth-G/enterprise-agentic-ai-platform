"""12-Factor Environment Configuration for Client Report Registry."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    app_name: str = "DataPlatform Client Report Registry & Lifecycle Agent"
    app_env: str = os.getenv("APP_ENV", "development")
    port: int = int(os.getenv("PORT", "8080"))
    state_db_path: Path = Path(os.getenv("STATE_DB_PATH", "/app/data/report_registry.sqlite"))
    knowledge_base_url: str = os.getenv("KNOWLEDGE_BASE_URL", "http://host.docker.internal:8095").rstrip("/")


def get_settings() -> Settings:
    s = Settings()
    s.state_db_path.parent.mkdir(parents=True, exist_ok=True)
    return s

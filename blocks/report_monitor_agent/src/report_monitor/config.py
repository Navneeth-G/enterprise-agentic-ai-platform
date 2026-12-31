"""12-Factor Environment Configuration for Report Monitor Agent."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    app_name: str = "DataPlatform Missed Report & Pipeline Monitoring Agent"
    app_env: str = os.getenv("APP_ENV", "development")
    port: int = int(os.getenv("PORT", "8080"))
    state_db_path: Path = Path(os.getenv("STATE_DB_PATH", "/app/data/report_monitor.sqlite"))
    evidence_dir: Path = Path(os.getenv("EVIDENCE_DIR", "/app/data/evidence"))
    knowledge_base_url: str = os.getenv("KNOWLEDGE_BASE_URL", "http://host.docker.internal:8095").rstrip("/")
    report_registry_url: str = os.getenv("REPORT_REGISTRY_URL", "http://host.docker.internal:8104").rstrip("/")
    dedup_window_minutes: int = int(os.getenv("DEDUP_WINDOW_MINUTES", "60"))


def get_settings() -> Settings:
    s = Settings()
    s.state_db_path.parent.mkdir(parents=True, exist_ok=True)
    s.evidence_dir.mkdir(parents=True, exist_ok=True)
    return s

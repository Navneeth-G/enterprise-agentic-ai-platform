"""12-Factor Environment Configuration for the Standalone Reconciliation Agent Block."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    app_name: str = "DataPlatform Cross-DB Reconciliation Agent"
    app_env: str = os.getenv("APP_ENV", "development")
    port: int = int(os.getenv("PORT", "8080"))
    state_db_path: Path = Path(os.getenv("STATE_DB_PATH", "/app/data/reconciliation.sqlite"))
    evidence_dir: Path = Path(os.getenv("EVIDENCE_DIR", "/app/data/evidence"))
    knowledge_base_url: str = os.getenv("KNOWLEDGE_BASE_URL", "http://host.docker.internal:8095").rstrip("/")
    safe_query_url: str = os.getenv("SAFE_QUERY_URL", "http://host.docker.internal:8000").rstrip("/")
    data_backend: str = os.getenv("DATA_BACKEND", "hybrid_mock").lower()  # hybrid_mock | safe_query_http | mock
    llm_provider: str = os.getenv("LLM_PROVIDER", "hybrid_auto").lower()
    llm_base_url: str = os.getenv("LLM_BASE_URL", "http://host.docker.internal:11434").rstrip("/")
    llm_model: str = os.getenv("LLM_MODEL", "llama3.2")
    llm_api_key: str = os.getenv("LLM_API_KEY", "")
    manager_email: str = os.getenv("MANAGER_EMAIL", "manager_platform_lead@example.com")
    max_loop_steps: int = int(os.getenv("MAX_LOOP_STEPS", "8"))


def get_settings() -> Settings:
    s = Settings()
    s.state_db_path.parent.mkdir(parents=True, exist_ok=True)
    s.evidence_dir.mkdir(parents=True, exist_ok=True)
    return s

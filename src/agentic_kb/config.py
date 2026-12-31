"""12-Factor Application Configuration for Local Docker & Azure Container Apps."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _parse_csv_env(name: str, default: list[str]) -> list[str]:
    raw = os.getenv(name, "").strip()
    if not raw:
        return list(default)
    return [item.strip() for item in raw.split(",") if item.strip()]


@dataclass
class Settings:
    app_name: str = "Agentic Enterprise Knowledge Base Platform"
    app_env: str = field(default_factory=lambda: os.getenv("APP_ENV", "development"))
    raw_files_dir: Path = field(
        default_factory=lambda: Path(os.getenv("RAW_FILES_DIR", "./raw_files")).resolve()
    )
    blob_storage_backend: str = field(
        default_factory=lambda: os.getenv("BLOB_STORAGE_BACKEND", "local").lower()
    )
    blob_root_dir: Path = field(
        default_factory=lambda: Path(os.getenv("BLOB_ROOT_DIR", "./data/blob_storage")).resolve()
    )
    azure_blob_connection_string: str = field(
        default_factory=lambda: os.getenv("AZURE_BLOB_CONNECTION_STRING", "")
    )
    azure_blob_container: str = field(
        default_factory=lambda: os.getenv("AZURE_BLOB_CONTAINER", "agentic-kb-snapshots")
    )
    state_db_path: Path = field(
        default_factory=lambda: Path(
            os.getenv("STATE_DB_PATH", "./data/state/control_plane.sqlite")
        ).resolve()
    )
    llm_provider: str = field(
        default_factory=lambda: os.getenv("LLM_PROVIDER", "hybrid_auto").lower()
    )
    llm_base_url: str = field(
        default_factory=lambda: os.getenv("LLM_BASE_URL", "http://host.docker.internal:11434")
    )
    llm_model: str = field(default_factory=lambda: os.getenv("LLM_MODEL", "llama3.2"))
    llm_api_key: str = field(default_factory=lambda: os.getenv("LLM_API_KEY", ""))
    collibra_mode: str = field(
        default_factory=lambda: os.getenv("COLLIBRA_MODE", "mock").lower()
    )
    collibra_base_url: str = field(
        default_factory=lambda: os.getenv("COLLIBRA_BASE_URL", "")
    )
    collibra_api_token: str = field(
        default_factory=lambda: os.getenv("COLLIBRA_API_TOKEN", "")
    )
    smtp_mode: str = field(
        default_factory=lambda: os.getenv("SMTP_MODE", "inbox_only").lower()
    )
    smtp_host: str = field(default_factory=lambda: os.getenv("SMTP_HOST", ""))
    smtp_port: int = field(default_factory=lambda: int(os.getenv("SMTP_PORT", "587")))
    eligible_developers: list[str] = field(
        default_factory=lambda: _parse_csv_env(
            "ELIGIBLE_DEVELOPERS",
            [
                "dev_alex@example.com",
                "dev_jordan@example.com",
                "dev_morgan@example.com",
                "dev_casey@example.com",
                "dev_taylor@example.com",
            ],
        )
    )
    manager_email: str = field(
        default_factory=lambda: os.getenv("MANAGER_EMAIL", "manager_platform_lead@example.com")
    )
    max_agent_loop_steps: int = field(
        default_factory=lambda: int(os.getenv("MAX_AGENT_LOOP_STEPS", "5"))
    )
    default_context_token_budget: int = field(
        default_factory=lambda: int(os.getenv("DEFAULT_CONTEXT_TOKEN_BUDGET", "900"))
    )

    def ensure_directories(self) -> None:
        self.raw_files_dir.mkdir(parents=True, exist_ok=True)
        self.blob_root_dir.mkdir(parents=True, exist_ok=True)
        self.state_db_path.parent.mkdir(parents=True, exist_ok=True)


def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_directories()
    return settings

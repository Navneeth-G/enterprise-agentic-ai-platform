"""12-Factor Environment Configuration for Enterprise Unified Orchestrator."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    app_name: str = "Enterprise Agentic AI Support Portal (One Place to Go)"
    app_env: str = os.getenv("APP_ENV", "development")
    port: int = int(os.getenv("PORT", "8080"))
    kb_url: str = os.getenv("KB_URL", "http://host.docker.internal:8095").rstrip("/")
    safe_query_url: str = os.getenv("SAFE_QUERY_URL", "http://host.docker.internal:8000").rstrip("/")
    recon_url: str = os.getenv("RECON_URL", "http://host.docker.internal:8101").rstrip("/")
    trade_pub_url: str = os.getenv("TRADE_PUB_URL", "http://host.docker.internal:8102").rstrip("/")
    report_monitor_url: str = os.getenv("REPORT_MONITOR_URL", "http://host.docker.internal:8103").rstrip("/")
    report_registry_url: str = os.getenv("REPORT_REGISTRY_URL", "http://host.docker.internal:8104").rstrip("/")
    http_timeout_sec: float = float(os.getenv("HTTP_TIMEOUT_SEC", "4.0"))


def get_settings() -> Settings:
    return Settings()

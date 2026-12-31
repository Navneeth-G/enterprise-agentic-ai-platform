"""Hexagonal Architecture Ports (Plug-and-Play Extension Contracts).

Every external integration and swappable engine in `agentic_kb` conforms to one of these
runtime-checkable Python Protocols. Team Leads and engineers can add or swap adapters
(e.g., Azure OpenAI, Purview/DataHub, Azure Blob SDK, MS Teams alerts, Postgres State DB)
by implementing the matching Port without modifying core agentic loop or governance logic.
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class LineageCatalogPort(Protocol):
    """Plug-and-play contract for Enterprise Data Catalogs (Collibra, Purview, DataHub, OpenMetadata)."""

    def fetch_catalog_assets(self) -> list[Any]: ...

    def fetch_technical_lineage(self) -> list[Any]: ...


@runtime_checkable
class LLMProviderPort(Protocol):
    """Plug-and-play contract for LLM engines (Ollama, Azure OpenAI, Copilot Models, vLLM, LiteLLM)."""

    def check_live_llm_health(self, force: bool = False) -> dict[str, Any]: ...

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        fallback_text: str = "",
        json_mode: bool = False,
        temperature: float = 0.1,
    ) -> Any: ...


@runtime_checkable
class NotificationChannelPort(Protocol):
    """Plug-and-play contract for Human-in-the-Loop alerting (SMTP Email, MS Teams, Slack, ServiceNow)."""

    def notify_eligible_developers(
        self, term_or_object: str, question: str, context_snippet: str, ticket_id: str
    ) -> list[str]: ...

    def notify_manager_conflict(
        self, entity_id: str, term_or_object: str, competing_claims: list[dict[str, object]], ticket_id: str
    ) -> str: ...

    def notify_manager_snapshot_ready(self, version_id: str, notes: str) -> str: ...


@runtime_checkable
class SnapshotStoragePort(Protocol):
    """Plug-and-play contract for Immutable Versioned Knowledge Storage (Local Disk, Azure Blob, S3/MinIO)."""

    def get_registry(self) -> dict[str, Any]: ...

    def compile_and_write_snapshot(
        self,
        entities: list[dict[str, Any]],
        claims_by_entity: dict[str, list[dict[str, Any]]],
        edges: list[dict[str, Any]],
        raw_corpus_tokens: int,
        author: str = "compiler_dag",
        promote_to_production: bool = False,
        notes: str = "",
    ) -> dict[str, Any]: ...

    def promote_or_rollback_version(self, target_version: str, actor_id: str) -> dict[str, Any]: ...

    def search_snapshot(
        self,
        query: str,
        top_k: int = 5,
        db_filter: str | None = None,
        entity_type: str | None = None,
        version_id: str | None = None,
    ) -> dict[str, Any]: ...

    def traverse_lineage_subgraph(
        self, asset_query: str, max_hops: int = 2, version_id: str | None = None
    ) -> dict[str, Any]: ...

"""Formal Hexagonal Port Contracts for the Reconciliation Agent Block."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class DataComparisonPort(Protocol):
    """Read-only source comparator (Safe Query HTTP or mock parity warehouse)."""

    def list_datasets(self) -> list[dict[str, Any]]: ...

    def fetch_dataset_snapshot(self, dataset_id: str, side: str) -> dict[str, Any] | None: ...


@runtime_checkable
class KnowledgeContextPort(Protocol):
    """Optional external Knowledge Base lookup (HTTP REST/MCP) for rules and lineage."""

    def get_mapping_context(self, dataset_id: str, table_names: list[str]) -> dict[str, Any]: ...


@runtime_checkable
class LLMProviderPort(Protocol):
    """Hot-swappable LLM summarizer (Ollama, Gemini, Claude, OpenAI, Copilot, hybrid_auto)."""

    def explain_mismatch(self, structured_diff: dict[str, Any]) -> dict[str, Any]: ...

    def health(self) -> dict[str, Any]: ...

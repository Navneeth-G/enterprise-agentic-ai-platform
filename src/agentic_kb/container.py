"""Dependency Injection Container wiring all modular platform services."""

from __future__ import annotations

from agentic_kb.agents.arbiter import ClaimConflictArbiter
from agentic_kb.agents.compiler_dag import KnowledgeCompilerDAG
from agentic_kb.agents.query_agent import KnowledgeQueryAgent
from agentic_kb.config import Settings, get_settings
from agentic_kb.llm.provider import UnifiedLLMClient
from agentic_kb.plugins.collibra import LineageConnector, build_collibra_connector
from agentic_kb.plugins.notifications import NotificationDispatcher
from agentic_kb.storage.blob_store import BlobSnapshotStore
from agentic_kb.storage.state_db import KillSwitchEngagedError, StateDB


class PlatformContainer:
    """Central runtime container holding stateless services and storage adapters."""

    def __init__(self, settings: Settings | None = None):
        self.settings = settings or get_settings()
        self.settings.ensure_directories()
        self.state_db = StateDB(self.settings.state_db_path)
        self.blob_store = BlobSnapshotStore(
            blob_root_dir=self.settings.blob_root_dir,
            backend=self.settings.blob_storage_backend,
        )
        self.collibra: LineageConnector = build_collibra_connector(
            mode=self.settings.collibra_mode,
            base_url=self.settings.collibra_base_url,
            api_token=self.settings.collibra_api_token,
        )
        self.notifier = NotificationDispatcher(self.settings, self.state_db)
        self.llm_client = UnifiedLLMClient(self.settings)
        self.compiler_dag = KnowledgeCompilerDAG(
            settings=self.settings,
            state_db=self.state_db,
            blob_store=self.blob_store,
            collibra=self.collibra,
            notifier=self.notifier,
            llm_client=self.llm_client,
        )
        self.arbiter = ClaimConflictArbiter(self.state_db, self.notifier)
        self.query_agent = KnowledgeQueryAgent(
            settings=self.settings,
            state_db=self.state_db,
            blob_store=self.blob_store,
            llm_client=self.llm_client,
        )

    def bootstrap_if_empty(self) -> None:
        """Compile initial v001 baseline snapshot automatically if Blob Storage has no snapshots yet."""
        reg = self.blob_store.get_registry()
        if reg.get("production_version") is None:
            try:
                self.compiler_dag.execute_pipeline(
                    triggered_by="startup_bootstrap",
                    trigger_source="initial_boot",
                    force_full_rebuild=True,
                    promote_to_production=True,
                )
            except KillSwitchEngagedError:
                pass


_SINGLETON: PlatformContainer | None = None


def get_container() -> PlatformContainer:
    global _SINGLETON
    if _SINGLETON is None:
        _SINGLETON = PlatformContainer()
    return _SINGLETON

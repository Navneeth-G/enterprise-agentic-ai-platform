"""MCP Server (FastMCP) exposing Reconciliation Agent tools."""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from reconciliation_agent.adapters import HttpKnowledgeContextAdapter, HybridDataComparisonAdapter
from reconciliation_agent.config import get_settings
from reconciliation_agent.engine import ReconciliationEngine
from reconciliation_agent.llm import UnifiedLLMClient
from reconciliation_agent.security import ActorContext, Role
from reconciliation_agent.storage import ReconciliationStateDB

mcp = FastMCP("EnterpriseReconciliationAgent")
_settings = get_settings()
_db = ReconciliationStateDB(_settings.state_db_path, _settings.evidence_dir)
_data = HybridDataComparisonAdapter(_settings)
_kb = HttpKnowledgeContextAdapter(_settings)
_llm = UnifiedLLMClient(_settings)
_engine = ReconciliationEngine(_settings, _db, _data, _kb, _llm)


@mcp.tool()
def list_parity_datasets() -> dict[str, Any]:
    """List cross-DB parity datasets available for Snowflake vs SQL Server/Oracle reconciliation."""
    return {"datasets": _data.list_datasets()}


@mcp.tool()
def run_cross_db_reconciliation(dataset_id: str) -> dict[str, Any]:
    """Run read-only parity comparison and classify root cause for any mismatch."""
    actor = ActorContext(actor_id="mcp_agent", role=Role.DOWNSTREAM_AGENT)
    return _engine.run_reconciliation(dataset_id, actor=actor, create_fix_approval=True)


@mcp.tool()
def get_reconciliation_run(run_id: str) -> dict[str, Any]:
    """Fetch full details and SHA-256 evidence metadata for a prior reconciliation run."""
    return _db.get_run(run_id) or {"error": "not_found", "run_id": run_id}


if __name__ == "__main__":
    mcp.run()

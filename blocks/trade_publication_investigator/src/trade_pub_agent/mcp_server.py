"""FastMCP server exposing Trade & Account Publication Investigator tools."""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from trade_pub_agent.adapters import HttpKBContextAdapter, MockInvestigationAdapter
from trade_pub_agent.config import get_settings
from trade_pub_agent.engine import TradePublicationInvestigator
from trade_pub_agent.security import ActorContext, Role
from trade_pub_agent.storage import TradePubStateDB

mcp = FastMCP("TradePublicationInvestigatorMCP")
_cfg = get_settings()
_db = TradePubStateDB(_cfg.state_db_path, _cfg.evidence_dir)
_data = MockInvestigationAdapter()
_inv = TradePublicationInvestigator(_db, _data, HttpKBContextAdapter(_cfg))


@mcp.tool()
def investigate_trade_or_account(entity_id: str) -> dict[str, Any]:
    """Run the 7-step publication playbook for a trade or account ID."""
    return _inv.investigate(entity_id, actor=ActorContext(actor_id="mcp_agent", role=Role.DOWNSTREAM_AGENT))


@mcp.tool()
def list_investigation_cases() -> dict[str, Any]:
    """List seeded trade/account IDs."""
    return {"cases": _data.list_cases()}


if __name__ == "__main__":
    mcp.run()

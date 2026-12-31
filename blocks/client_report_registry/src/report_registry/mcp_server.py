"""FastMCP server exposing Client Report Registry tools."""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from report_registry.config import get_settings
from report_registry.storage import ReportRegistryDB

mcp = FastMCP("ClientReportRegistryMCP")
_cfg = get_settings()
_db = ReportRegistryDB(_cfg.state_db_path, _cfg.knowledge_base_url)


@mcp.tool()
def list_client_reports(client_name: str | None = None, status: str | None = None) -> dict[str, Any]:
    """List client reports across all clients, schedules, channels, and Active/Paused/Disabled statuses."""
    return {"reports": _db.list_reports(client_name=client_name, status=status)}


@mcp.tool()
def get_report_history(report_id: str) -> dict[str, Any]:
    """Get immutable version change history for a report."""
    return {"report_id": report_id, "history": _db.get_history(report_id)}


if __name__ == "__main__":
    mcp.run()

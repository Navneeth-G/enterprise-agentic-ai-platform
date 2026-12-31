"""FastMCP server exposing Report Monitor Agent tools."""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from report_monitor.config import get_settings
from report_monitor.engine import ReportMonitorEngine
from report_monitor.security import ActorContext, Role
from report_monitor.storage import MonitorStateDB

mcp = FastMCP("ReportMonitorAgentMCP")
_cfg = get_settings()
_db = MonitorStateDB(_cfg.state_db_path, _cfg.evidence_dir)
_eng = ReportMonitorEngine(_cfg, _db)


@mcp.tool()
def ingest_pipeline_alert(report_id: str, client_name: str, source_system: str, message: str) -> dict[str, Any]:
    """Ingest a missed-report or pipeline alert with storm deduplication and failure-matrix diagnosis."""
    return _eng.ingest_alert(report_id, client_name, source_system, message, actor=ActorContext(actor_id="mcp_agent", role=Role.DOWNSTREAM_AGENT))


@mcp.tool()
def list_open_incidents() -> dict[str, Any]:
    """List diagnosed report incidents."""
    return {"incidents": _db.list_incidents()}


if __name__ == "__main__":
    mcp.run()

"""Standards-Compliant Model Context Protocol (MCP) Server for Downstream AI Agents.

Exposes 5 deterministic, token-optimized Pre-SQL Context Discovery Tools:
  1. resolve_business_term(term)
  2. discover_relevant_assets(intent, db_filter, top_k)
  3. get_table_deep_context(asset_name_or_id)
  4. get_lineage_subgraph(asset_name_or_id, hops)
  5. validate_and_explain_sql(sql_query, dialect)

Run standalone via stdio for MCP clients:
  python -m agentic_kb.interfaces.mcp_server
"""

from __future__ import annotations

import json
from typing import Any

from mcp.server.fastmcp import FastMCP

from agentic_kb.container import get_container

mcp = FastMCP("AgenticEnterpriseKnowledgeBase")


MCP_TOOL_CATALOG: list[dict[str, Any]] = [
    {
        "name": "resolve_business_term",
        "description": "Resolve canonical enterprise domain definition, confidence score (0%-100%), and Manager-lock status for an acronym or business term before writing queries.",
        "parameters": {"term": "string"},
    },
    {
        "name": "discover_relevant_assets",
        "description": "Find the top authoritative tables, views, stored procedures, or scripts across SQL Server, Oracle, and Snowflake for a business topic (e.g. 'trades', 'watermarks') within a strict token budget.",
        "parameters": {"intent": "string", "db_filter": "optional(sqlserver|oracle|snowflake)", "top_k": "int=5"},
    },
    {
        "name": "get_table_deep_context",
        "description": "Retrieve deep table/view business purpose, columns, operational caveats, and immediate upstream/downstream dependencies.",
        "parameters": {"asset_name_or_id": "string"},
    },
    {
        "name": "get_lineage_subgraph",
        "description": "Traverse 1-4 hops of cross-database lineage (Collibra + sqlglot AST + script glue) around any table, view, stored procedure, or runner script.",
        "parameters": {"asset_name_or_id": "string", "hops": "int=2"},
    },
    {
        "name": "validate_and_explain_sql",
        "description": "Statically parse a draft SQL query via sqlglot, map referenced tables against verified Production KB, detect cross-DB dialect errors, and explain business meaning without executing SQL.",
        "parameters": {"sql_query": "string", "dialect": "snowflake|sqlserver|oracle"},
    },
    {
        "name": "export_source_catalog",
        "description": "Export full verified table/column/join/privacy-label catalog for a database source (e.g. 'sqlserver_trades', 'oracle_trades', 'snowflake') so Safe Query or any downstream SQL gateway can write grounded queries.",
        "parameters": {"source": "string"},
    },
]


@mcp.tool()
def resolve_business_term(term: str) -> str:
    """Resolve canonical definition and confidence score for a domain term or abbreviation."""
    c = get_container()
    c.bootstrap_if_empty()
    return json.dumps(c.query_agent.resolve_business_term(term), indent=2)


@mcp.tool()
def discover_relevant_assets(intent: str, db_filter: str = "", top_k: int = 5) -> str:
    """Discover authoritative tables, views, and workflows across SQL Server, Oracle, and Snowflake."""
    c = get_container()
    c.bootstrap_if_empty()
    return json.dumps(
        c.query_agent.discover_relevant_assets(intent, db_filter=db_filter or None, top_k=top_k),
        indent=2,
    )


@mcp.tool()
def get_table_deep_context(asset_name_or_id: str) -> str:
    """Get deep business context, columns, operational caveats, and lineage for a specific DB object."""
    c = get_container()
    c.bootstrap_if_empty()
    return json.dumps(c.query_agent.get_table_deep_context(asset_name_or_id), indent=2)


@mcp.tool()
def get_lineage_subgraph(asset_name_or_id: str, hops: int = 2) -> str:
    """Traverse multi-hop upstream and downstream dependencies across SQL Server, Oracle, and Snowflake."""
    c = get_container()
    c.bootstrap_if_empty()
    return json.dumps(c.query_agent.get_lineage_subgraph(asset_name_or_id, hops=hops), indent=2)


@mcp.tool()
def validate_and_explain_sql(sql_query: str, dialect: str = "snowflake") -> str:
    """Validate SQL AST via sqlglot, check against verified KB metadata, and explain business logic."""
    c = get_container()
    c.bootstrap_if_empty()
    return json.dumps(c.query_agent.validate_and_explain_sql(sql_query, dialect=dialect), indent=2)


@mcp.tool()
def export_source_catalog(source: str) -> str:
    """Export verified schema catalog (tables, columns, sureness, privacy labels, joins) for Safe Query or any SQL gateway."""
    c = get_container()
    c.bootstrap_if_empty()
    return json.dumps(c.query_agent.export_source_catalog(source), indent=2)


if __name__ == "__main__":
    mcp.run()

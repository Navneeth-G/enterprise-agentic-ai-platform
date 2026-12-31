"""Deterministic Multi-Dialect SQL AST Parser (SQL Server / T-SQL, Oracle, Snowflake) via sqlglot.

Zero-token, zero-execution static analysis extracting:
- Source tables & views (READS_FROM)
- Target tables, views, or stored procedures (WRITES_TO / DEFINES)
- Referenced columns, join predicates, and filter conditions
- Dialect compatibility & static destructive-SQL safety checks
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import sqlglot
from sqlglot import exp

from agentic_kb.security.guardrails import SecurityGuardrails

DIALECT_MAP: dict[str, str] = {
    "sqlserver": "tsql",
    "tsql": "tsql",
    "mssql": "tsql",
    "oracle": "oracle",
    "snowflake": "snowflake",
    "postgres": "postgres",
}


@dataclass
class ParsedSQLAnalysis:
    dialect: str
    is_valid_ast: bool
    parse_errors: list[str] = field(default_factory=list)
    statement_types: list[str] = field(default_factory=list)
    source_objects: list[str] = field(default_factory=list)
    target_objects: list[str] = field(default_factory=list)
    columns_referenced: list[str] = field(default_factory=list)
    join_conditions: list[str] = field(default_factory=list)
    where_predicates: list[str] = field(default_factory=list)
    safety_report: dict[str, Any] = field(default_factory=dict)


class SQLLineageParser:
    """Static AST lineage extractor powered by sqlglot."""

    # Pre-normalize positional placeholders like ?1, ?2 (common in Python/Snowflake runners)
    PLACEHOLDER_RE = re.compile(r"\?(\d+)")

    @classmethod
    def normalize_sql_for_parse(cls, sql_text: str) -> str:
        return cls.PLACEHOLDER_RE.sub(r":param_\1", sql_text or "")

    @classmethod
    def analyze_sql(cls, sql_text: str, dialect: str = "snowflake") -> ParsedSQLAnalysis:
        sg_dialect = DIALECT_MAP.get(dialect.lower(), "snowflake")
        safety = SecurityGuardrails.inspect_sql_static_safety(sql_text)
        normalized = cls.normalize_sql_for_parse(sql_text)

        try:
            statements = [s for s in sqlglot.parse(normalized, read=sg_dialect) if s is not None]
        except Exception as exc:
            # Fallback generic parse + regex table extraction if vendor procedural wrapper blocks full AST
            return cls._fallback_extract(sql_text, dialect, str(exc), safety)

        stmt_types: list[str] = []
        sources: set[str] = set()
        targets: set[str] = set()
        columns: set[str] = set()
        joins: list[str] = []
        wheres: list[str] = []
        cte_aliases: set[str] = set()

        for stmt in statements:
            stmt_types.append(stmt.key.upper())

            for cte in stmt.find_all(exp.CTE):
                if cte.alias:
                    cte_aliases.add(cte.alias.upper())

            # Detect target objects (CREATE VIEW/TABLE, INSERT, MERGE, UPDATE)
            if isinstance(stmt, (exp.Create, exp.Insert, exp.Merge, exp.Update)):
                target_tbl = stmt.find(exp.Table)
                if target_tbl:
                    fqn = cls._format_table_fqn(target_tbl)
                    if fqn.upper() not in cte_aliases:
                        targets.add(fqn)

            # Detect all referenced tables
            for tbl in stmt.find_all(exp.Table):
                fqn = cls._format_table_fqn(tbl)
                if not fqn or fqn.upper() in cte_aliases:
                    continue
                if fqn not in targets:
                    sources.add(fqn)

            for col in stmt.find_all(exp.Column):
                col_str = f"{col.table}.{col.name}" if col.table else col.name
                if col_str:
                    columns.add(col_str)

            for j in stmt.find_all(exp.Join):
                on_expr = j.args.get("on")
                if on_expr is not None:
                    joins.append(on_expr.sql(dialect=sg_dialect))

            for w in stmt.find_all(exp.Where):
                wheres.append(w.this.sql(dialect=sg_dialect))

        return ParsedSQLAnalysis(
            dialect=dialect.lower(),
            is_valid_ast=True,
            statement_types=sorted(set(stmt_types)),
            source_objects=sorted(sources),
            target_objects=sorted(targets),
            columns_referenced=sorted(columns),
            join_conditions=joins,
            where_predicates=wheres,
            safety_report=safety,
        )

    @staticmethod
    def _format_table_fqn(tbl: exp.Table) -> str:
        parts = [p for p in (tbl.catalog, tbl.db, tbl.name) if p]
        return ".".join(parts)

    @classmethod
    def _fallback_extract(
        cls, sql_text: str, dialect: str, err: str, safety: dict[str, Any]
    ) -> ParsedSQLAnalysis:
        tbl_hits = re.findall(
            r"\b(?:FROM|JOIN|INTO|UPDATE|VIEW|PROCEDURE)\s+([A-Za-z0-9_.\[\]\"]+)",
            sql_text or "",
            flags=re.IGNORECASE,
        )
        cleaned = sorted({t.strip("[]\"") for t in tbl_hits if t.upper() not in {"SELECT", "DUAL"}})
        return ParsedSQLAnalysis(
            dialect=dialect.lower(),
            is_valid_ast=False,
            parse_errors=[err],
            source_objects=cleaned,
            safety_report=safety,
        )

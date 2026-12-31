"""Connectors: one per kind of source (architecture section 26)."""
from __future__ import annotations

from .. import config
from .base import Connector, Estimate, LoginTooPowerful, QueryFailed, QueryResult, RunningQuery

_KINDS: dict[str, type[Connector]] = {}
_cache: dict[str, Connector] = {}


def _kinds() -> dict[str, type[Connector]]:
    if not _KINDS:
        from .sqlserver import SqlServerConnector

        _KINDS["sqlserver"] = SqlServerConnector
        try:
            from .oracle import OracleConnector

            _KINDS["oracle"] = OracleConnector
        except ImportError:
            pass
    return _KINDS


def get(source_name: str) -> Connector:
    if source_name not in _cache:
        settings = config.source(source_name)
        _cache[source_name] = _kinds()[settings["kind"]](source_name, settings)
    return _cache[source_name]


__all__ = ["Connector", "Estimate", "LoginTooPowerful", "QueryFailed", "QueryResult", "RunningQuery", "get"]

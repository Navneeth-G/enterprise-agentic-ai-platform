"""Safe Query's own database (architecture section 27).

Safe Query connects as sq_app, which can add records but never change or delete
them. The password is fetched from the secret store when connecting.
"""
from __future__ import annotations

import os
import threading
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .. import secret_store

_pool: ConnectionPool | None = None
_lock = threading.Lock()


def _conninfo(search_path: str = "safe_query") -> str:
    return psycopg.conninfo.make_conninfo(
        host=os.environ.get("SAFE_QUERY_DB_HOST", "safe-query-db"),
        dbname=os.environ.get("SAFE_QUERY_DB_NAME", "safe_query"),
        user=os.environ.get("SAFE_QUERY_DB_USER", "sq_app"),
        options=f"-c search_path={search_path}",
        application_name="safe-query",
    )


def pool() -> ConnectionPool:
    global _pool
    with _lock:
        if _pool is None:
            _pool = ConnectionPool(
                _conninfo(),
                kwargs={"password": secret_store.fetch("SQ_APP_DB_PASSWORD"), "row_factory": dict_row,
                        "autocommit": True},
                min_size=1, max_size=10, open=True,
            )
        return _pool


@contextmanager
def connection():
    with pool().connection() as conn:
        yield conn


def query(sql: str, params: tuple | dict = ()) -> list[dict]:
    with connection() as conn:
        cur = conn.execute(sql, params)
        return cur.fetchall() if cur.description else []


def one(sql: str, params: tuple | dict = ()) -> dict | None:
    rows = query(sql, params)
    return rows[0] if rows else None


def execute(sql: str, params: tuple | dict = ()) -> None:
    with connection() as conn:
        conn.execute(sql, params)


_lg_pool: ConnectionPool | None = None


def langgraph_pool() -> ConnectionPool:
    """LangGraph's saved state of each request, in its own schema of the same database."""
    global _lg_pool
    with _lock:
        if _lg_pool is None:
            _lg_pool = ConnectionPool(
                _conninfo("langgraph"),
                kwargs={"password": secret_store.fetch("SQ_APP_DB_PASSWORD"), "row_factory": dict_row,
                        "autocommit": True, "prepare_threshold": 0},
                min_size=1, max_size=10, open=True,
            )
        return _lg_pool

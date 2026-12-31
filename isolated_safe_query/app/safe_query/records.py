"""What each agent was given and answered, kept for the developer view (90 days).

Before anything is saved: result rows are removed, text values inside queries are
hidden, and private values found in text are hidden. A record that can't be saved
never stops a request.
"""
from __future__ import annotations

import datetime as dt
import functools
import logging
import re
from typing import Any

from psycopg.types.json import Jsonb

from . import audit, store
from .guardrails import sql_guard

log = logging.getLogger("safe_query.records")

QUERY_KEYS = ("query", "your_last_query", "right_query")
DATA_KEYS = ("values", "smallest", "largest")  # a column summary can hold real values
# Names that describe the database's structure. What is written like a name (no spaces, no @) is kept as it is;
# anything else under these keys is checked like other text, because an answer can put a value there.
STRUCTURE_KEYS = ("column", "columns", "table", "tables", "type", "label", "sureness", "dialect", "source",
                  "allowed_extra_functions")
NAME = re.compile(r"[A-Za-z_][\w$#]*(\.[\w$#\[\]]+)*")
NOT_SHOWN = "not shown"
FROM_ROWS = "not shown: it describes the rows"


@functools.lru_cache(maxsize=4096)
def _hide(text: str) -> str:
    return audit.hide(text) or ""


def safe_copy(value: Any, dialect: str = "tsql", key: str = "") -> Any:
    """A copy of what an agent saw or said that may be kept."""
    if key == "rows" and isinstance(value, list):
        return f"{len(value)} rows, not shown"
    if key in DATA_KEYS and value is not None:
        return NOT_SHOWN
    if isinstance(value, dict):
        dialect = value.get("dialect") or dialect
        return {k: safe_copy(v, dialect, str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [safe_copy(v, dialect, key) for v in value]
    if isinstance(value, str):
        if key in QUERY_KEYS:
            return sql_guard.redact_sql(value, dialect)
        return value if key in STRUCTURE_KEYS and NAME.fullmatch(value) else _hide(value)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return _hide(str(value))


def _was_given_rows(value: Any) -> bool:
    if isinstance(value, dict):
        return bool(value.get("rows")) and isinstance(value.get("rows"), list) or any(map(_was_given_rows,
                                                                                          value.values()))
    return isinstance(value, list) and any(map(_was_given_rows, value))


def save_call(job_id: str, agent: str, version: str | None, model: str, started_at: dt.datetime, duration_ms: int,
              input_tokens: int | None, output_tokens: int | None, outcome: str, given: dict,
              answered: dict | None, lookups: list | None = None) -> None:
    try:
        context = given.get("context")
        dialect = context.get("dialect", "tsql") if isinstance(context, dict) else "tsql"
        kept = safe_copy(answered, dialect) if answered is not None else None
        if kept and "summary" in kept and _was_given_rows(given):
            kept["summary"] = FROM_ROWS
        store.execute(
            "INSERT INTO agent_calls (job_id, agent, instructions_version, model, started_at, duration_ms, "
            "input_tokens, output_tokens, outcome, given, answered, lookups) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (job_id, agent, version, model, started_at, duration_ms, input_tokens, output_tokens, outcome,
             Jsonb(safe_copy(given, dialect)), None if kept is None else Jsonb(kept),
             Jsonb(safe_copy(lookups or [], dialect))))
    except Exception:  # the record is for developers: it must never stop a request
        log.warning("could not keep the record of a call to %s", agent, exc_info=True)


def calls_for(job_id: str) -> list[dict]:
    return store.query("SELECT * FROM agent_calls WHERE job_id = %s ORDER BY call_id", (job_id,))


def agent_stats(days: int = 7) -> list[dict]:
    """How each agent did over the last days: calls, failures, time and tokens."""
    return store.query(
        "SELECT agent, count(*) AS calls, count(*) FILTER (WHERE outcome <> 'ok') AS failures, "
        "(avg(duration_ms) / 1000)::float AS avg_s, coalesce(sum(input_tokens), 0)::bigint AS input_tokens, "
        "coalesce(sum(output_tokens), 0)::bigint AS output_tokens FROM agent_calls "
        "WHERE created_at > now() - make_interval(days => %s) GROUP BY agent ORDER BY agent", (days,))


def worst(agent: str, limit: int = 10) -> list[dict]:
    """The newest cases that went wrong for one agent: no usable answer, or its step said no."""
    step_actor = agent.replace("_", " ").capitalize()  # "query_checker" signs its steps "Query checker"
    return store.query(
        "SELECT job_id, created_at, 'no usable answer: ' || outcome AS what, NULL AS reason FROM agent_calls "
        "WHERE agent = %s AND outcome <> 'ok' "
        "UNION ALL SELECT job_id, created_at, 'said no', reason FROM step_events "
        "WHERE actor = %s AND decision <> 'yes' ORDER BY created_at DESC LIMIT %s", (agent, step_actor, limit))


def drop_old(days: int = 90) -> int:
    return len(store.query("DELETE FROM agent_calls WHERE created_at < now() - make_interval(days => %s) "
                           "RETURNING call_id", (days,)))

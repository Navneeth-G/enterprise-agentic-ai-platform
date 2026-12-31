"""Limits and their ceilings (architecture sections 10 and 22).

The manager sets limits per agent and source (settings table, newest row wins);
DevOps or security set the ceilings in app/config/ceilings.yaml. No limit can go
above its ceiling, and every limit applies to every request.
"""
from __future__ import annotations

from . import config, store
from .reasons import Refused

LIMITS = ("record_rows", "summary_rows", "structure_page", "time_limit_s", "quick_wait_s", "long_query_mail_s",
          "requests_per_hour",
          "monitor_every_s", "label_round_every_s")


def ceilings() -> dict:
    return config.load("ceilings")["ceilings"]


def defaults() -> dict:
    return config.load("ceilings")["defaults"]


def current_setting(agent: str, source: str, switch: str) -> str | None:
    """Newest value, most specific first: this agent and source, this agent, this source, everyone."""
    row = store.one(
        "SELECT value FROM settings WHERE switch = %s AND agent IN (%s, '*') AND source IN (%s, '*') "
        "ORDER BY (agent <> '*') DESC, (source <> '*') DESC, setting_id DESC LIMIT 1",
        (switch, agent, source))
    return row["value"] if row else None


def get(agent: str, source: str, name: str) -> float:
    value = current_setting(agent, source, name)
    number = float(value) if value is not None else float(defaults()[name])
    ceiling = ceilings().get(name)
    return min(number, float(ceiling)) if ceiling is not None else number  # never above the ceiling


def get_int(agent: str, source: str, name: str) -> int:
    return int(get(agent, source, name))


def set_limit(agent: str, source: str, name: str, value: float, changed_by: str, why: str) -> None:
    if name not in LIMITS:
        raise Refused("CHECK_FAILED", f"{name} is not a limit")
    if value <= 0:
        raise Refused("CHECK_FAILED", "A limit must be more than zero.")
    ceiling = ceilings().get(name)
    if ceiling is not None and value > float(ceiling):
        raise Refused("LIMIT_ABOVE_CEILING", f"{name} can't be {value:g}: the ceiling is {float(ceiling):g}.")
    store.execute("INSERT INTO settings (agent, source, switch, value, changed_by, why) VALUES (%s,%s,%s,%s,%s,%s)",
                  (agent, source, name, str(value), changed_by, why))

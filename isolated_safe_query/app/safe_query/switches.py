"""The switches on the settings page (architecture sections 21 and 22).

For each agent and source: what it may do, and how changes are guarded. Rules:
- A switch can never give more power than the database login has. If the source has no
  login for that level, or the login lacks the right, the switch stays off (greyed out).
- Only managers can change switches. Every change is saved with who, when and why.
- Some rules are not switches at all: the guardrail checks, hiding private data, the
  audit log and the change size limit. They are not listed here, so nobody can turn them off.
"""
from __future__ import annotations

import time

from . import audit, config, connectors, limits, store
from .reasons import Refused
from .signin import Identity

CAN_SWITCH = ("managers",)

# name: (plain words, default, the login level and right it needs)
ON_OFF = {
    "can_read_data": ("Can read data", True, None),
    "can_read_definitions": ("Can read definitions", True, None),
    "can_add_rows": ("Can add rows", False, ("change_rows", "INSERT")),
    "can_change_rows": ("Can change rows", False, ("change_rows", "UPDATE")),
    "can_delete_rows": ("Can delete rows", False, ("change_rows", "DELETE")),
    "can_change_tables": ("Can change tables (create, alter, drop)", False, ("change_structure", "ALTER")),
    "ask_approval": ("Ask for approval before any change", True, None),
    "take_backup": ("Take a backup before any change", True, None),
}
# name: (plain words, default, ceiling)
NUMBERS = {
    "approvals_needed": ("Approvals needed", 2, 10),
    "keep_backups_days": ("Keep backups for (days)", 30, 365),
    "approval_hours": ("Time to approve (hours)", 24, 168),
}
TEXTS = {"approvers": ("Approvers", "approvers")}  # a list in config/approver_lists.yaml

CHANGE_KINDS = {"insert": "can_add_rows", "update": "can_change_rows", "delete": "can_delete_rows"}

_login_cache: dict[tuple[str, str], tuple[float, bool, str]] = {}


def _raw(agent: str, source: str, name: str) -> str | None:
    return limits.current_setting(agent, source, name)


def on(agent: str, source: str, name: str) -> bool:
    words, default, needs = ON_OFF[name]
    value = _raw(agent, source, name)
    is_on = default if value is None else value == "on"
    if is_on and needs:  # never more than the login allows, even if the login changed later
        is_on = login_allows(source, name)[0]
    return is_on


def number(agent: str, source: str, name: str) -> float:
    words, default, ceiling = NUMBERS[name]
    value = _raw(agent, source, name)
    return min(float(value) if value is not None else float(default), float(ceiling))


def text(agent: str, source: str, name: str) -> str:
    value = _raw(agent, source, name)
    return value if value is not None else TEXTS[name][1]


def login_allows(source: str, name: str) -> tuple[bool, str]:
    """Whether the database login itself allows what this switch would allow."""
    needs = ON_OFF[name][2]
    if not needs:
        return True, ""
    level, right = needs
    key = (source, name)
    cached = _login_cache.get(key)
    if cached and time.time() - cached[0] < 60:
        return cached[1], cached[2]
    if level not in config.source(source).get("logins", {}):
        result = (False, "The database gives Safe Query no login for this.")
    else:
        try:
            conn = connectors.get(source)
            rights = conn.login_rights(level)
            have = set().union(*(v for v in rights.values() if isinstance(v, set)))
            result = (right in have, "" if right in have else f"The database login can't {right.lower()}.")
            if result[0]:
                conn.verify_login(level)  # and it can do no more than its level
        except connectors.base.LoginTooPowerful:
            result = (False, "The database login can do more than its level, so it is not used.")
        except Exception:
            result = (False, "The database login could not be checked.")
    _login_cache[key] = (time.time(), *result)
    return result


def set_switch(who: Identity, agent: str, source: str, name: str, value: str, why: str) -> None:
    if who.kind != "person" or not who.in_group(*CAN_SWITCH):
        raise Refused("NOT_ALLOWED")
    if not why or len(why.strip()) < 3:
        raise Refused("REASON_NEEDED")
    if name in ON_OFF:
        if value not in ("on", "off"):
            raise Refused("CHECK_FAILED", "A switch is on or off.")
        if value == "on":
            allowed, reason = login_allows(source, name)
            if not allowed:
                raise Refused("SWITCH_ABOVE_LOGIN", f"{ON_OFF[name][0]} can't be switched on. {reason}")
    elif name in NUMBERS:
        try:
            n = float(value)
        except ValueError:
            raise Refused("CHECK_FAILED", "Please give a number.") from None
        ceiling = NUMBERS[name][2]
        if n < 0 or n > ceiling:
            raise Refused("LIMIT_ABOVE_CEILING", f"{NUMBERS[name][0]} must be between 0 and {ceiling:g}.")
        value = f"{n:g}"
    elif name in TEXTS:
        lists = approver_lists()
        if value not in lists:
            raise Refused("CHECK_FAILED", f"Unknown list. Known lists: {', '.join(sorted(lists))}.")
    else:
        raise Refused("CHECK_FAILED", f"{name} is not a switch.")
    person = who.email or who.name
    store.execute("INSERT INTO settings (agent, source, switch, value, changed_by, why) VALUES (%s,%s,%s,%s,%s,%s)",
                  (agent, source, name, value, person, why.strip()))
    audit.record(f"setting-{agent}-{source}", "switch changed", agent=agent, source=source, responsible=person,
                 status=f"{name}={value}", why=audit.hide(why.strip()))


def approver_lists() -> dict[str, list[str]]:
    """The people on each list (a stand-in for the company's mail lists and groups)."""
    return config.load("approver_lists")["lists"]


def for_page(agent: str, source: str) -> dict:
    """Everything the settings page shows for one agent and source."""
    return {
        "switches": [{"name": n, "words": w, "on": on(agent, source, n), "allowed": login_allows(source, n)[0],
                      "why_not": login_allows(source, n)[1], "part2": bool(needs) or n in ("ask_approval", "take_backup")}
                     for n, (w, d, needs) in ON_OFF.items()],
        "numbers": [{"name": n, "words": w, "value": number(agent, source, n), "ceiling": c}
                    for n, (w, d, c) in NUMBERS.items()],
        "approvers": text(agent, source, "approvers"),
        "lists": sorted(approver_lists()),
    }

"""Role rules: which sources and tables each agent may use (architecture section 13).

Kept in Safe Query's own database (access_rights, access_tables), seeded from
app/config/access_seed.yaml, and changed by a manager on the Agents page
(section 29). Who is asking comes from the sign-in, never from the request (section 9):
adding an agent here gives it a role, not a sign-in.
"""
from __future__ import annotations

import re

from . import audit, config, connectors, store
from .reasons import Refused
from .signin import Identity

CAN_CHANGE = ("managers",)
SAFE_QUERY_OWN = ("label-helper",)              # Safe Query's own identities are not edited here
NAME = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")  # as the sign-in names an agent


def agent_info(agent: str) -> dict:
    row = store.one("SELECT agent, team, responsible FROM access_rights WHERE agent = %s", (agent,))
    if not row:
        raise Refused("NOT_SIGNED_IN", "This agent is not known to Safe Query.")
    return row


def allowed_tables(agent: str, source: str) -> set[str]:
    agent_info(agent)
    if source not in config.sources():
        raise Refused("UNKNOWN_SOURCE")
    rows = store.query("SELECT table_name FROM access_tables WHERE agent = %s AND source = %s", (agent, source))
    if not rows:
        raise Refused("SOURCE_NOT_ALLOWED")
    return {r["table_name"].upper() for r in rows}


def allowed_sources(agent: str) -> list[str]:
    return [r["source"] for r in store.query("SELECT DISTINCT source FROM access_tables WHERE agent = %s ORDER BY 1",
                                              (agent,))]


def responsible_person(agent: str) -> str | None:
    row = store.one("SELECT responsible FROM access_rights WHERE agent = %s", (agent,))
    return row["responsible"] if row else None


# --- what the Agents page shows and changes ------------------------------------------------------
def listing() -> list[dict]:
    """Every agent with its team, responsible person and tables per source."""
    out = {r["agent"]: {**r, "sources": {}} for r in store.query(
        "SELECT agent, team, responsible, display_name FROM access_rights WHERE agent <> '*' ORDER BY agent")}
    for r in store.query("SELECT agent, source, table_name FROM access_tables ORDER BY source, table_name"):
        if r["agent"] in out:
            out[r["agent"]]["sources"].setdefault(r["source"], []).append(r["table_name"].upper())
    return list(out.values())


def display_names() -> dict[str, str]:
    """The agents that have a plain name. The others are shown by their sign-in name."""
    return {r["agent"]: r["display_name"] for r in store.query(
        "SELECT agent, display_name FROM access_rights WHERE display_name IS NOT NULL")}


def display_name(agent: str) -> str:
    row = store.one("SELECT display_name FROM access_rights WHERE agent = %s", (agent,))
    return (row or {}).get("display_name") or agent


def choices(source: str) -> list[str]:
    """What an agent can be given on a source: whole schemas (SCHEMA.*) and single tables."""
    if source not in config.sources():
        raise Refused("UNKNOWN_SOURCE")
    schema = connectors.get(source).schema()
    return ([f"{s}.*".upper() for s in sorted(schema)]
            + sorted(f"{s}.{t}".upper() for s, tables in schema.items() for t in tables))


def save_agent(who: Identity, agent: str, team: str, responsible: str, why: str, name: str = "") -> None:
    person = _may_change(who, agent, why)
    team, responsible, name = team.strip(), responsible.strip(), name.strip()[:80]
    if not team or "@" not in responsible:
        raise Refused("CHECK_FAILED", "Please give the team and the responsible person's email.")
    if name and store.one("SELECT 1 FROM access_rights WHERE agent <> %s AND (lower(display_name) = lower(%s) "
                          "OR lower(agent) = lower(%s))", (agent, name, name)):
        raise Refused("CHECK_FAILED", f"Another agent is already called {name}.")
    store.execute("INSERT INTO access_rights (agent, team, responsible, display_name) VALUES (%s,%s,%s,%s) "
                  "ON CONFLICT (agent) DO UPDATE SET team = EXCLUDED.team, responsible = EXCLUDED.responsible, "
                  "display_name = EXCLUDED.display_name", (agent, team, responsible, name or None))
    _record(agent, "*", f"saved: {name or agent}, team {team}, {responsible}", person, why)


def set_tables(who: Identity, agent: str, source: str, tables: list[str], why: str) -> None:
    """The tables this agent may use on one source. An empty list takes the source away."""
    person = _may_change(who, agent, why)
    if not store.one("SELECT 1 FROM access_rights WHERE agent = %s", (agent,)):
        raise Refused("CHECK_FAILED", "Add the agent first.")
    if source not in config.sources():
        raise Refused("UNKNOWN_SOURCE")
    wanted = sorted({t.strip().upper() for t in tables if t.strip()})
    if wanted:
        unknown = sorted(set(wanted) - set(choices(source)))
        if unknown:
            raise Refused("CHECK_FAILED", f"Not on this source: {', '.join(unknown)}.")
    with store.connection() as conn, conn.transaction():
        conn.execute("DELETE FROM access_tables WHERE agent = %s AND source = %s", (agent, source))
        for table in wanted:
            conn.execute("INSERT INTO access_tables (agent, source, table_name) VALUES (%s,%s,%s)",
                         (agent, source, table))
    _record(agent, source, ", ".join(wanted) or "removed", person, why)


def remove_agent(who: Identity, agent: str, why: str) -> None:
    person = _may_change(who, agent, why)
    if not store.one("SELECT 1 FROM access_rights WHERE agent = %s", (agent,)):
        raise Refused("CHECK_FAILED", "This agent is not known to Safe Query.")
    with store.connection() as conn, conn.transaction():
        conn.execute("DELETE FROM access_tables WHERE agent = %s", (agent,))
        conn.execute("DELETE FROM access_rights WHERE agent = %s", (agent,))
    _record(agent, "*", "removed", person, why)


def _may_change(who: Identity, agent: str, why: str) -> str:
    if who.kind != "person" or not who.in_group(*CAN_CHANGE):
        raise Refused("NOT_ALLOWED")
    if not why or len(why.strip()) < 3:
        raise Refused("REASON_NEEDED")
    if agent in SAFE_QUERY_OWN or not NAME.match(agent):
        raise Refused("CHECK_FAILED", "An agent's name is small letters, numbers and dashes, "
                                      "as the sign-in names it. Safe Query's own helper can't be changed.")
    return who.email or who.name


def _record(agent: str, source: str, what: str, person: str, why: str) -> None:
    """Who changed what and why: in the settings history (also read by setup) and the audit log."""
    store.execute("INSERT INTO settings (agent, source, switch, value, changed_by, why) VALUES (%s,%s,'access',%s,%s,%s)",
                  (agent, source, what, person, why.strip()))
    audit.record(f"access-{agent}", "access changed", agent=agent, source=source, responsible=person,
                 status=what, why=audit.hide(why.strip()))

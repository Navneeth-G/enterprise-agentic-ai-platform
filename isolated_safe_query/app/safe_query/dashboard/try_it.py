"""The Try it page: the manager and tech lead test Safe Query by typing questions, then it is switched off.

A typed question is asked by the demo agent try-it-agent through the front door, like any agent's, so
every guardrail applies and private values stay hidden. Who typed it is written in the audit log.
It is off until a manager switches it on, and can't be switched on where the demo agent has no
password (AGENT_SECRET_TRY_IT: leave it unset at work).
"""
from __future__ import annotations

import os

import httpx

from .. import access, audit, config, store
from ..reasons import Refused
from ..signin import Identity

AGENT = "try-it-agent"
CAN_USE = ("managers", "tech-leads")
SWITCH = "try_page"
EXAMPLES = ("How many trades did each desk make in 2025?", "Which desk has the highest total amount?",
            "Show the names and emails of 3 clients.", "How big is it?")
WHY = "Asked from the test page"


def _secret() -> str:
    return os.environ.get("AGENT_SECRET_TRY_IT", "")


def can_be_offered() -> bool:
    return bool(_secret())


def switched_on() -> bool:
    row = store.one("SELECT value FROM settings WHERE agent = '*' AND source = '*' AND switch = %s "
                    "ORDER BY setting_id DESC LIMIT 1", (SWITCH,))
    return bool(row) and row["value"] == "on"


def available() -> bool:
    return can_be_offered() and switched_on()


def switch(who: Identity, value: str, why: str) -> None:
    if not who.in_group("managers"):
        raise Refused("NOT_ALLOWED")
    if len(why.strip()) < 3:
        raise Refused("REASON_NEEDED")
    if value not in ("on", "off") or (value == "on" and not can_be_offered()):
        raise Refused("CHECK_FAILED", "The test page can't be switched on here.")
    person = who.email or who.name
    store.execute("INSERT INTO settings (agent, source, switch, value, changed_by, why) VALUES ('*','*',%s,%s,%s,%s)",
                  (SWITCH, value, person, why.strip()))
    audit.record(f"setting-{SWITCH}", "switch changed", responsible=person, status=value, why=audit.hide(why.strip()))


def _token() -> str:
    """The demo agent signs in like any agent."""
    sign_in = os.environ.get("SIGN_IN_INTERNAL_URL", "http://sign-in:8080/realms/safe-query")
    reply = httpx.post(f"{sign_in}/protocol/openid-connect/token", timeout=30,
                       data={"grant_type": "client_credentials", "client_id": AGENT, "client_secret": _secret()})
    reply.raise_for_status()
    return reply.json()["access_token"]


def _front_door(method: str, path: str, **kw) -> dict:
    base = os.environ.get("SAFE_QUERY_URL", "http://safe-query:8000").rstrip("/")
    try:
        reply = httpx.request(method, f"{base}{path}", headers={"Authorization": f"Bearer {_token()}"},
                              timeout=120, **kw)
        reply.raise_for_status()
        return reply.json()
    except httpx.HTTPError:
        raise Refused("CHECK_FAILED", "Safe Query could not be reached. Please try again in a minute.") from None


def sources() -> list[str]:
    return access.allowed_sources(AGENT)


def named_sources() -> list[tuple[str, str]]:
    """For the list on the page: each database's plain name, SQL Server first."""
    return [(s, config.source(s).get("description", s)) for s in sorted(sources(), reverse=True)]


def ask(who: Identity, question: str, source: str) -> str:
    """Asks the question and gives back the job number."""
    question = question.strip()[:4000]
    if not question or source not in sources():
        raise Refused("CHECK_FAILED", "Please type a question and choose a database.")
    out = _front_door("POST", "/v1/ask", json={"question": question, "source": source, "why": WHY})
    audit.record(out["job_id"], "asked from test page", agent=AGENT, responsible=who.email or who.name,
                 source=source)
    if not store.one("SELECT 1 FROM query_jobs WHERE job_id = %s", (out["job_id"],)):
        # Turned away before it became a request (everything stopped, fair use): there is no page for it.
        raise Refused(out.get("reason_code") or "CHECK_FAILED", out.get("reason") or out.get("clarify"))
    return out["job_id"]


def answer(job_id: str) -> dict:
    """The governed answer, as the demo agent gets it: masked and limited."""
    try:
        return _front_door("GET", f"/v1/jobs/{job_id}/result")
    except Refused as no:  # the rest of the request's page is still worth seeing
        return {"rows": [], "reason": no.detail}


def recent() -> list[dict]:
    return store.query(
        "SELECT a.job_id, a.responsible, j.status, r.request FROM audit_log a "
        "LEFT JOIN query_jobs j ON j.job_id = a.job_id "
        "LEFT JOIN LATERAL (SELECT request FROM audit_log x WHERE x.job_id = a.job_id AND x.event = 'received' "
        "  ORDER BY audit_id LIMIT 1) r ON true "
        "WHERE a.event = 'asked from test page' ORDER BY a.audit_id DESC LIMIT 10")

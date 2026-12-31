"""Helpers for the part 2 tests (milestones 11 to 14).

A "typed change" stands in for the Query writer: the test says exactly which change the
agent wants, so the test checks the fixed rules, not the AI model. Every other part of
the request is the real flow. The real Query writer writing a change is tested once too.
"""
import contextlib
import time

import httpx

import pytest

from conftest import sample_db_admin
from safe_query import agents, changes, service, store, switches
from safe_query.contract import AskRequest
from safe_query.signin import Identity

SOURCE = "sqlserver_trades"
AGENT = "change-test-agent"
ASKER = Identity("agent", AGENT)
WHY = "testing part 2 changes"
MAILBOX = "http://test-mail:8025"
MANAGER = Identity("person", "mia.manager", ("managers",), "mia.manager@example.com")
TECH_LEAD = Identity("person", "tom.techlead", ("tech-leads",), "tom.techlead@example.com")
VIEWER = Identity("person", "vic.viewer", ("viewers",), "vic.viewer@example.com")
ANA = Identity("person", "ana.approver", ("approvers",), "ana.approver@example.com")  # responsible for the agent
ALI = Identity("person", "ali.approver", ("approvers",), "ali.approver@example.com")
ABE = Identity("person", "abe.approver", ("approvers",), "abe.approver@example.com")
DEFAULTS = {"can_add_rows": "off", "can_change_rows": "off", "can_delete_rows": "off", "ask_approval": "on",
            "take_backup": "on", "approvals_needed": "2", "approval_hours": "24", "can_read_data": "on",
            "can_read_definitions": "on", "keep_backups_days": "30", "approvers": "approvers"}
TARGETS = sorted([("EQ", 2025, 2600, "agreed in January"), ("FX", 2025, 2500, None), ("FI", 2025, 2400, None),
           ("CM", 2025, 2450, None), ("EQ", 2026, 2800, None), ("FX", 2026, 2700, "ask Greta Moreau about this"),
           ("FI", 2026, 2500, None), ("CM", 2026, 2600, None)], key=lambda r: (r[1], r[0]))


def switch(name: str, value, agent: str = AGENT, source: str = SOURCE) -> None:
    switches.set_switch(MANAGER, agent, source, name, str(value), "part 2 test")


@contextlib.contextmanager
def switched(**values):
    """Sets switches for one test, and back to the defaults after it."""
    for name, value in values.items():
        switch(name, value)
    try:
        yield
    finally:
        for name in values:
            switch(name, DEFAULTS[name])


def targets(conn) -> list[tuple]:
    cur = conn.cursor()
    cur.execute("SELECT desk_code, target_year, target_trades, note FROM dbo.DESK_TARGETS ORDER BY target_year, desk_code")
    return [tuple(r) for r in cur.fetchall()]


def reset_targets(conn) -> None:
    """Puts the made-up targets back as the setup wrote them."""
    cur = conn.cursor()
    cur.execute("DELETE FROM dbo.DESK_TARGETS")
    for row in TARGETS:
        cur.execute("INSERT INTO dbo.DESK_TARGETS (desk_code, target_year, target_trades, note) VALUES (?,?,?,?)", *row)



@contextlib.contextmanager
def typed(sql: str, checker_says: bool = True):
    """The Query writer writes exactly this change; the Query checker agrees (or not)."""
    real = agents.ask

    def fake(agent, shape, job_id, parent=None, think=False, **parts):
        if agent == "query_writer":
            return agents.WrittenQuery(query=sql), "test"
        if agent == "query_checker":
            return agents.QueryVerdict(answers_request=checker_says, reason="test"), "test"
        if agent == "explainer":
            raise agents.ModelUnavailable("the tests use the fixed-rule description")
        return real(agent, shape, job_id, parent, think, **parts)

    agents.ask = fake
    try:
        yield
    finally:
        agents.ask = real


def ask_change(sql: str, request: str = "make the change", agent: Identity = ASKER, wait: bool = True):
    with typed(sql):
        out = service.ask(agent, AskRequest(question=request, why=WHY, source=SOURCE, tables=["dbo.DESK_TARGETS"]))
    while wait and out.status == "running":
        time.sleep(1)
        out = service.get(agent, out.job_id)
    return out


def status(job_id: str) -> str:
    return store.one("SELECT status FROM query_jobs WHERE job_id = %s", (job_id,))["status"]


def wait_status(job_id: str, not_in=("running", "waiting_for_approval"), timeout=90) -> str:
    end = time.time() + timeout
    while time.time() < end:
        s = status(job_id)
        if s not in not_in:
            return s
        time.sleep(1)
    raise AssertionError(f"{job_id} still {status(job_id)}")


def result(job_id: str, agent: Identity = ASKER):
    return service.get(agent, job_id)


def events(job_id: str) -> list[str]:
    return [e["event"] for e in changes.events(job_id)]


def mails(text: str) -> list[dict]:
    r = httpx.get(f"{MAILBOX}/api/v1/search", params={"query": text}, timeout=10)
    r.raise_for_status()
    return r.json()["messages"]


def mail_text(message_id: str) -> str:
    r = httpx.get(f"{MAILBOX}/api/v1/message/{message_id}", timeout=10)
    r.raise_for_status()
    return r.json()["Text"]


def backup_of(job_id: str) -> str | None:
    row = store.one("SELECT backup_id FROM change_events WHERE job_id = %s AND event = 'changed'", (job_id,))
    return row["backup_id"] if row else None


def wait_for(check, timeout=60.0, every=0.5):
    end = time.time() + timeout
    while time.time() < end:
        value = check()
        if value:
            return value
        time.sleep(every)
    raise AssertionError("waited too long")


@pytest.fixture
def db():
    """The sample database as its admin sees it; the targets are put back after each test."""
    conn = sample_db_admin()
    reset_targets(conn)
    yield conn
    reset_targets(conn)
    conn.close()

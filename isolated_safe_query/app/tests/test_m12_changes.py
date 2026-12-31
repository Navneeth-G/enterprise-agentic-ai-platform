"""Milestone 12: the change flow.

Done when: a test change runs, and a stopped or mismatched change is fully undone.
"""
import time

import pytest

from part2 import (AGENT, ASKER, MANAGER, SOURCE, TARGETS, VIEWER, ask_change, backup_of, db, events,  # noqa: F401
                   result, switched, targets, wait_for)
from safe_query import catalog, changes, connectors, runner
from safe_query.connectors.base import ChangePlan
from safe_query.guardrails import change_guard
from safe_query.reasons import Refused
from safe_query.signin import Identity

FI_2026 = "UPDATE dbo.DESK_TARGETS SET target_trades = 2750 WHERE desk_code = 'FI' AND target_year = 2026"


def ctx():
    return runner.guard_context(AGENT, SOURCE, catalog.catalog_labels(SOURCE))


def check(sql, kinds=("insert", "update", "delete")):
    return change_guard.check(sql, ctx(), set(kinds))


# --- the guardrails for a change -------------------------------------------------------------------
def test_a_good_change_passes_every_check():
    cc = check(FI_2026)
    assert cc.ok, cc.reason
    assert cc.kind == "update" and cc.table == "DBO.DESK_TARGETS" and cc.set_columns == ["target_trades"]
    assert {c.number for c in cc.checks} >= {1, 2, 3, 4, 5, 6, 11}
    assert cc.count_sql.upper().startswith("SELECT COUNT(*)")


@pytest.mark.parametrize("sql, code", [
    ("UPDATE dbo.DESK_TARGETS SET target_trades = 1", "NO_CONDITION"),             # check 11
    ("DELETE FROM dbo.DESK_TARGETS", "NO_CONDITION"),
    ("DELETE FROM dbo.TRADES WHERE trade_id = 1", "TABLE_NOT_ALLOWED"),            # not in the role
    ("UPDATE dbo.DESK_TARGETS SET target_trades = 1 WHERE desk_code = 'FX'; DELETE FROM dbo.DESK_TARGETS "
     "WHERE desk_code = 'EQ'", "MULTIPLE_COMMANDS"),
    ("UPDATE t SET target_trades = 1 FROM dbo.DESK_TARGETS t JOIN dbo.DESKS d ON d.desk_code = t.desk_code "
     "WHERE d.desk_code = 'FX'", "NOT_READ_ONLY"),                                   # no joins in a change
    ("UPDATE TOP (1) dbo.DESK_TARGETS SET target_trades = 1 WHERE target_year = 2025", "PARSE_FAILED"),
    ("DELETE FROM dbo.DESK_TARGETS OUTPUT deleted.note WHERE desk_code = 'FX'", "PARSE_FAILED"),
    ("INSERT INTO dbo.DESK_TARGETS VALUES ('EQ', 2030, 1, NULL)", "UNKNOWN_COLUMN"),  # columns must be named
    ("UPDATE dbo.DESK_TARGETS SET nothing = 1 WHERE desk_code = 'FX'", "UNKNOWN_COLUMN"),
    ("UPDATE dbo.DESK_TARGETS SET target_trades = 1 WHERE desk_code IN (SELECT client_name FROM dbo.CLIENTS)",
     "TABLE_NOT_ALLOWED"),
    ("DROP TABLE dbo.DESK_TARGETS", "NOT_READ_ONLY"),
    ("SELECT desk_code FROM dbo.DESK_TARGETS", "NOT_READ_ONLY"),
])
def test_the_change_checks_say_no(sql, code):
    cc = check(sql)
    assert not cc.ok and cc.code == code, (cc.code, cc.reason)


def test_a_kind_of_change_that_is_switched_off_is_refused():
    cc = check("DELETE FROM dbo.DESK_TARGETS WHERE desk_code = 'FX'", kinds=("update",))
    assert not cc.ok and cc.code == "NOT_READ_ONLY" and "switched off" in cc.reason


def test_people_see_a_change_with_text_values_hidden():
    sql = "UPDATE dbo.DESK_TARGETS SET note = 'call Greta Moreau' WHERE desk_code = 'FX' AND target_year = 2026"
    c = ctx()
    shown = change_guard.redact_change(sql, c.dialect, c.label_of, c.default_schema, "DBO.DESK_TARGETS")
    assert "Greta" not in shown and "'?'" in shown  # the note is "not sure": hidden
    assert "'FX'" in shown and "2026" in shown      # a safe column's value is shown


# --- the flow --------------------------------------------------------------------------------------
def test_a_read_only_agent_cant_change(db):
    out = ask_change(FI_2026, agent=Identity("agent", "test-agent"))
    assert out.status in ("failed", "refused") and out.reason_code in ("NOT_READ_ONLY", "TABLE_NOT_ALLOWED")
    assert targets(db) == TARGETS


def test_a_test_change_runs(db):
    with switched(can_change_rows="on", ask_approval="off"):
        out = ask_change(FI_2026, "Set the FI desk's 2026 target to 2750 trades")
    assert out.status == "answered", (out.reason_code, out.reason)
    assert "rows changed: 1" in out.notes and any(n.startswith("backup: b-") for n in out.notes)
    assert ("FI", 2026, 2750, None) in targets(db)
    assert events(out.job_id)[:1] == ["requested"] and "changed" in events(out.job_id)
    cr = changes.request(out.job_id)
    assert cr["preview_rows"] == 1 and cr["approvals_needed"] == 0 and cr["backup_on"]


def test_undo_puts_it_back(db):
    with switched(can_change_rows="on", ask_approval="off"):
        out = ask_change(FI_2026)
    assert out.status == "answered"
    backup_id = backup_of(out.job_id)
    with pytest.raises(Refused):
        changes.request_undo(VIEWER, backup_id, "viewers can't undo")
    changes.request_undo(MANAGER, backup_id, "undo test")
    changes.tick()  # the change rules run every few seconds; here at once
    wait_for(lambda: "undone" in events(out.job_id) or "undo failed" in events(out.job_id))
    assert "undone" in events(out.job_id)
    assert targets(db) == TARGETS
    with pytest.raises(Refused):
        changes.request_undo(MANAGER, backup_id, "twice")


def _plan(statements, expected):
    return ChangePlan(statements=[(s, None) for s in statements], expected_rows=expected)


def test_a_mismatched_change_is_fully_undone(db):
    conn = connectors.get(SOURCE)
    rq = conn.start_change(_plan(["UPDATE dbo.DESK_TARGETS SET target_trades = 1 WHERE target_year = 2025"], 1), 60)
    rq.wait(60)
    assert rq.state == "failed" and rq.failure.kind == "CHANGE_MISMATCH" and rq.changed_rows == 4
    assert targets(db) == TARGETS  # all four rows as they were


def test_a_stopped_change_is_fully_undone(db):
    conn = connectors.get(SOURCE)
    rq = conn.start_change(_plan(["UPDATE dbo.DESK_TARGETS SET target_trades = 1 WHERE target_year = 2026",
                                  "WAITFOR DELAY '00:00:30'"], 4), 120)
    wait_for(lambda: rq.state == "running", 30)
    time.sleep(3)  # the update has run, the change is not saved yet
    rq.stop()
    rq.wait(60)
    assert rq.state == "stopped"
    assert targets(db) == TARGETS


def test_a_failing_change_changes_nothing(db):
    conn = connectors.get(SOURCE)
    rq = conn.start_change(_plan(["UPDATE dbo.DESK_TARGETS SET target_trades = 1 WHERE desk_code = 'EQ'",
                                  "UPDATE dbo.DESK_TARGETS SET desk_code = 'ZZ' WHERE desk_code = 'FX'"], 4), 60)
    rq.wait(60)  # the second update breaks the link to DESKS
    assert rq.state == "failed" and rq.failure.kind == "DATABASE_ERROR"
    assert targets(db) == TARGETS


def test_the_change_login_can_change_only_its_table():
    conn = connectors.get(SOURCE)
    rq = conn.start_change(_plan(["UPDATE dbo.DESKS SET desk_name = desk_name WHERE desk_code = 'FX'"], 1), 60)
    rq.wait(60)  # the first lock: the database itself says no
    assert rq.state == "failed" and "permission" in rq.failure.raw_message.lower()


def test_the_real_query_writer_writes_a_change(db):
    """No typed change: the agents write and check it, the fixed rules do the rest."""
    from conftest import finished
    from safe_query import service
    from safe_query.contract import AskRequest

    with switched(can_change_rows="on", ask_approval="off"):
        out = finished(ASKER, service.ask(ASKER, AskRequest(
            question="Set target_trades to 2750 for desk_code FI and target_year 2026 in the desk targets table.",
            why="testing the real Query writer", source=SOURCE, tables=["dbo.DESK_TARGETS"])))
    assert out.status == "answered", (out.reason_code, out.reason)
    assert "rows changed: 1" in out.notes
    assert ("FI", 2026, 2750, None) in targets(db)
    assert sorted(r for r in targets(db) if r[:2] != ("FI", 2026)) == sorted(r for r in TARGETS if r[:2] != ("FI", 2026))

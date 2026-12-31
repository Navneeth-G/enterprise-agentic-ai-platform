"""Milestone 13: approvals.

Done when: a change runs only after enough approvals, self-approval and changed queries are
refused, and a paused request survives a restart.

The request is paused by this test process; the Safe Query service, another process, resumes
it from the saved state once people decide. So every approved change here is also proof that a
paused request goes on in a process that never saw it start (as after a restart).
"""
import contextlib
import re

import pytest

from part2 import (ABE, ALI, ANA, AGENT, MANAGER, SOURCE, TARGETS, TECH_LEAD, ask_change, db, events,  # noqa: F401
                   mail_text, mails, result, status, switched, targets, wait_for, wait_status)
from safe_query import changes, controls, store
from safe_query.reasons import Refused
from safe_query.signin import Identity
from test_m10_dashboard import DASH, csrf, sign_in

EQ_2026 = "UPDATE dbo.DESK_TARGETS SET target_trades = 2900 WHERE desk_code = 'EQ' AND target_year = 2026"
NOTE = "UPDATE dbo.DESK_TARGETS SET note = 'call Greta Moreau' WHERE desk_code = 'CM' AND target_year = 2026"


def waiting(sql=EQ_2026, request="Set the EQ desk's 2026 target to 2900 trades"):
    out = ask_change(sql, request)
    assert out.status == "waiting_for_approval", (out.reason_code, out.reason)
    assert status(out.job_id) == "waiting_for_approval"
    return out, changes.request(out.job_id)


@pytest.fixture
def change_on():
    with switched(can_change_rows="on"):
        yield


def test_a_change_runs_only_after_enough_approvals(db, change_on):
    out, cr = waiting()
    assert cr["approvals_needed"] == 2 and "approvals needed: 2" in out.notes
    assert targets(db) == TARGETS  # nothing changed yet
    changes.approve(ALI, out.job_id, cr["query_hash"])
    changes.tick()
    assert status(out.job_id) == "waiting_for_approval"  # 1 of 2
    changes.approve(ABE, out.job_id, cr["query_hash"])
    assert wait_status(out.job_id) == "answered"
    assert ("EQ", 2026, 2900, None) in targets(db)
    done = result(out.job_id)
    assert done.status == "answered" and "rows changed: 1" in done.notes
    assert events(out.job_id)[-1] == "changed"


def test_the_approvers_get_a_mail_with_only_a_link(db, change_on):
    out, cr = waiting(NOTE, "Put a note on the CM desk's 2026 target")
    found = wait_for(lambda: mails(f"{out.job_id} approval"), 30)
    to = {a["Address"] for m in found for a in m["To"]}
    assert to == {"ana.approver@example.com", "ali.approver@example.com", "abe.approver@example.com"}
    text = mail_text(found[0]["ID"])
    assert f"/approvals/{out.job_id}" in text
    assert "Greta" not in text and "Moreau" not in text  # the note is hidden in mails too
    assert not re.search(r"/approve\b", text)  # a link to the page, not an Approve button
    assert "Greta" not in (cr["query_shown"] or "") and "Greta" not in str(cr["examples"])
    controls.stop_request(MANAGER, out.job_id, "end of the mail test")
    assert wait_status(out.job_id) == "stopped"
    assert targets(db) == TARGETS


def test_self_approval_agents_and_outsiders_are_refused(db, change_on):
    out, cr = waiting()
    tries = [(ANA, "SELF_APPROVAL"),                      # responsible for the asking agent
             (Identity("agent", AGENT), "NOT_ALLOWED"),   # no agent ever approves
             (Identity("agent", "test-agent"), "NOT_ALLOWED"),
             (TECH_LEAD, "NOT_AN_APPROVER"),              # not on the approvers list
             (Identity("person", "mallory", ("viewers",), "ali.approver@example.com"), "NOT_AN_APPROVER")]
    for who, code in tries:
        with pytest.raises(Refused) as no:
            changes.approve(who, out.job_id, cr["query_hash"])
        assert no.value.code == code, who
    changes.approve(ALI, out.job_id, cr["query_hash"])
    with pytest.raises(Refused) as no:
        changes.approve(ALI, out.job_id, cr["query_hash"])
    assert no.value.code == "ALREADY_APPROVED"
    assert store.one("SELECT count(*) AS n FROM change_events WHERE job_id = %s AND event = 'approved'",
                     (out.job_id,))["n"] == 1
    controls.stop_request(MANAGER, out.job_id, "end of the test")
    assert wait_status(out.job_id) == "stopped"
    assert targets(db) == TARGETS


def test_approvals_belong_to_one_exact_query(db, change_on):
    out, cr = waiting()
    with pytest.raises(Refused) as no:  # the approver saw another version of the change
        changes.approve(ALI, out.job_id, "0123456789abcdef")
    assert no.value.code == "QUERY_CHANGED"
    controls.stop_request(MANAGER, out.job_id, "end of the test")
    wait_status(out.job_id)


def test_one_reject_stops_the_change(db, change_on):
    out, cr = waiting()
    changes.approve(ALI, out.job_id, cr["query_hash"])
    with pytest.raises(Refused) as no:
        changes.reject(ABE, out.job_id, cr["query_hash"], "")
    assert no.value.code == "REASON_NEEDED"
    changes.reject(ABE, out.job_id, cr["query_hash"], "the target is agreed already")
    assert wait_status(out.job_id) == "refused"
    done = result(out.job_id)
    assert done.reason_code == "REJECTED" and "agreed already" in done.reason
    assert targets(db) == TARGETS
    assert wait_for(lambda: mails(f"{out.job_id} rejected"), 30)


def test_not_enough_approvals_in_time_ends_as_expired(db, change_on):
    with switched(approval_hours="0"):
        out = ask_change(EQ_2026)
    assert out.status == "expired"
    assert targets(db) == TARGETS
    assert "expired" in events(out.job_id)


def test_a_change_bigger_than_the_size_limit_always_needs_an_approval(db, change_on, monkeypatch):
    monkeypatch.setattr(changes, "size_limit", lambda: 3)  # the real limit is 1,000 rows; the sample has 8
    with switched(ask_approval="off"):
        out = ask_change("UPDATE dbo.DESK_TARGETS SET target_trades = target_trades + 1 WHERE target_year = 2026")
    assert out.status == "waiting_for_approval"
    cr = changes.request(out.job_id)
    assert cr["size_limit_hit"] and cr["approvals_needed"] == 1 and cr["preview_rows"] == 4
    controls.stop_request(MANAGER, out.job_id, "end of the test")
    wait_status(out.job_id)
    assert targets(db) == TARGETS


@pytest.mark.parametrize("sql", [
    "UPDATE dbo.DESK_TARGETS SET target_trades = target_trades + 1 WHERE 1 = 1",
    "UPDATE dbo.DESK_TARGETS SET target_trades = target_trades + 1 WHERE desk_code IS NOT NULL",
    "DELETE FROM dbo.DESK_TARGETS WHERE target_year > 0",
])
def test_a_change_to_every_row_always_needs_a_person(db, change_on, sql):
    """A condition that is always true gets past "say which rows", so the rows are counted."""
    with switched(ask_approval="off", can_delete_rows="on"):
        out = ask_change(sql)
    assert out.status == "waiting_for_approval", (out.status, out.reason_code, out.reason)
    assert targets(db) == TARGETS  # nothing changed
    cr = changes.request(out.job_id)
    assert cr["approvals_needed"] == 1 and cr["preview_rows"] == len(TARGETS)
    assert cr["description"].startswith("This touches every row in the table.")
    controls.stop_request(MANAGER, out.job_id, "end of the test")
    wait_status(out.job_id)
    assert targets(db) == TARGETS


def test_data_that_changed_while_waiting_is_a_mismatch(db, change_on):
    out, cr = waiting("UPDATE dbo.DESK_TARGETS SET note = NULL WHERE target_year = 2025 AND target_trades > 2550",
                      "Clear the notes of 2025 targets above 2550 trades")
    assert cr["preview_rows"] == 1  # EQ only
    db.cursor().execute("UPDATE dbo.DESK_TARGETS SET target_trades = 2560 WHERE desk_code = 'FX' AND target_year = 2025")
    changes.approve(ALI, out.job_id, cr["query_hash"])
    changes.approve(ABE, out.job_id, cr["query_hash"])
    assert wait_status(out.job_id) == "failed"
    assert result(out.job_id).reason_code == "CHANGE_MISMATCH"
    assert ("EQ", 2025, 2600, "agreed in January") in targets(db)  # undone: the note is still there
    assert "mismatch" in events(out.job_id)


def test_my_approvals_inbox_and_the_buttons(db, change_on):
    out, cr = waiting()
    abe, ana = sign_in("abe.approver"), sign_in("ana.approver")
    try:
        inbox = abe.get(f"{DASH}/approvals?tab=waiting").text
        assert out.job_id in inbox
        assert out.job_id not in ana.get(f"{DASH}/approvals?tab=waiting").text  # her own agent's request
        page = abe.get(f"{DASH}/approvals/{out.job_id}").text
        assert "Approve" in page and "Reject" in page and cr["query_hash"] in page
        assert ">Approve<" not in ana.get(f"{DASH}/approvals/{out.job_id}").text
        r = abe.post(f"{DASH}/approvals/{out.job_id}/approve",
                     data={"csrf": csrf(abe, f"/approvals/{out.job_id}"), "query_hash": cr["query_hash"]})
        assert r.status_code == 303
        r = ana.post(f"{DASH}/approvals/{out.job_id}/approve",
                     data={"csrf": csrf(ana, f"/approvals/{out.job_id}"), "query_hash": cr["query_hash"]})
        assert r.status_code == 403 and "own request" in r.text
        assert out.job_id in abe.get(f"{DASH}/approvals?tab=approved").text
        overview = sign_in("mia.manager").get(f"{DASH}/").text
        assert "Changes waiting for approval" in overview and out.job_id in overview
    finally:
        abe.close()
        ana.close()
    changes.approve(ALI, out.job_id, cr["query_hash"])
    assert wait_status(out.job_id) == "answered"
    assert ("EQ", 2026, 2900, None) in targets(db)


def test_approve_and_undo_pressed_on_the_real_dashboard(db, change_on):
    """The dashboard only records the decision. Safe Query itself runs the change, because only it can reach
    the backups. So this test never calls the change rules: pressing the buttons must be enough."""
    out, cr = waiting()
    for user in ("ali.approver", "abe.approver"):
        with contextlib.closing(sign_in(user)) as c:
            page = f"/approvals/{out.job_id}"
            r = c.post(f"{DASH}{page}/approve", data={"csrf": csrf(c, page), "query_hash": cr["query_hash"]})
            assert r.status_code == 303, r.text[:300]
    assert wait_status(out.job_id) == "answered", store.one(
        "SELECT result FROM query_jobs WHERE job_id = %s", (out.job_id,))
    assert ("EQ", 2026, 2900, None) in targets(db)
    backup_id = store.one("SELECT backup_id FROM backups WHERE job_id = %s", (out.job_id,))["backup_id"]
    with contextlib.closing(sign_in("mia.manager")) as c:
        page = f"/backups/{backup_id}"
        r = c.post(f"{DASH}{page}/undo", data={"csrf": csrf(c, page), "sure": "yes", "why": "testing the button"})
        assert r.status_code == 303, r.text[:300]
    wait_for(lambda: [e for e in events(out.job_id) if e in ("undone", "undo failed")], 40)
    assert events(out.job_id)[-1] == "undone"
    assert targets(db) == TARGETS
    with contextlib.closing(sign_in("mia.manager")) as c:  # the page still opens, and shows what happened
        r = c.get(f"{DASH}{page}")
        assert r.status_code == 200 and "used for undo" in r.text and "testing the button" in r.text

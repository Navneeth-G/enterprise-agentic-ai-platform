"""Milestone 14: backups.

Done when: a deleted row can be put back from its backup, and expired backups are removed by the rules.
"""
import contextlib
import datetime as dt

import pytest

from part2 import (MANAGER, SOURCE, TARGETS, VIEWER, ask_change, backup_of, db, events,  # noqa: F401
                   mail_text, mails, switched, targets, wait_for)
from safe_query import backups, changes, store
from safe_query.reasons import Refused
from test_m10_dashboard import DASH, sign_in

DELETE_CM = "DELETE FROM dbo.DESK_TARGETS WHERE desk_code = 'CM' AND target_year = 2025"
ADD_EQ = "INSERT INTO dbo.DESK_TARGETS (desk_code, target_year, target_trades) VALUES ('EQ', 2027, 3000)"


def undo(backup_id, job_id):
    changes.request_undo(MANAGER, backup_id, "put it back")
    changes.tick()
    wait_for(lambda: {"undone", "undo failed"} & set(events(job_id)))
    assert "undone" in events(job_id)


def test_a_deleted_row_is_put_back_from_its_backup(db):
    with switched(can_delete_rows="on", ask_approval="off"):
        out = ask_change(DELETE_CM, "Delete the CM desk's 2025 target")
    assert out.status == "answered", (out.reason_code, out.reason)
    assert ("CM", 2025, 2450, None) not in targets(db)
    backup_id = backup_of(out.job_id)
    assert backup_id and backup_id.startswith("b-") and f"backup: {backup_id}" in out.notes
    b = backups.info(backup_id)
    assert b["row_count"] == 1 and b["kind"] == "delete" and b["key_columns"] == ["desk_code", "target_year"]
    inside = backups.load(backup_id)  # fixed rules only: the real row as it was
    assert inside["rows"] == [["CM", 2025, 2450, None]]
    done = wait_for(lambda: mails(f"{out.job_id} done"), 30)
    assert f"/backups/{backup_id}" in mail_text(done[0]["ID"])  # the Undo link
    undo(backup_id, out.job_id)
    assert targets(db) == TARGETS
    assert backups.info(backup_id)["used_for_undo"]


def test_added_rows_are_removed_by_undo(db):
    with switched(can_add_rows="on", ask_approval="off"):
        out = ask_change(ADD_EQ, "Add a 2027 target of 3000 trades for the EQ desk")
    assert out.status == "answered", (out.reason_code, out.reason)
    assert ("EQ", 2027, 3000, None) in targets(db)
    backup_id = backup_of(out.job_id)
    assert backups.load(backup_id)["rows"] == [["EQ", 2027]]  # which rows were added: their keys
    undo(backup_id, out.job_id)
    assert targets(db) == TARGETS


def test_no_backup_means_no_change(db, monkeypatch):
    def broken():
        raise backups.BackupFailed("the backup space is down")

    monkeypatch.setattr(backups, "_container", broken)
    with switched(can_delete_rows="on", ask_approval="off"):
        out = ask_change(DELETE_CM)
    assert out.status == "failed" and out.reason_code == "BACKUP_FAILED"
    assert targets(db) == TARGETS
    assert "backup failed" in events(out.job_id)


def test_with_backups_off_every_mail_says_it_cant_be_undone(db):
    with switched(can_change_rows="on", ask_approval="off", take_backup="off"):
        out = ask_change("UPDATE dbo.DESK_TARGETS SET target_trades = 2410 WHERE desk_code = 'FI' AND target_year = 2025")
    assert out.status == "answered" and "no backup, this can't be undone" in out.notes
    assert backup_of(out.job_id) is None
    found = wait_for(lambda: mails(f"{out.job_id} done"), 30)
    assert "can't be undone" in mail_text(found[0]["ID"])


def test_switching_backups_off_asks_are_you_sure():
    with contextlib.closing(sign_in("mia.manager")) as c:
        page = c.get(f"{DASH}/settings").text
        assert "Are you sure? While backups are off" in page
    with pytest.raises(Refused):
        backups.keep_longer(VIEWER, "b-0001", "viewers can't")


def test_the_dashboard_shows_which_backups_exist_never_what_is_inside(db):
    with switched(can_change_rows="on", ask_approval="off"):
        out = ask_change("UPDATE dbo.DESK_TARGETS SET note = 'checked' WHERE desk_code = 'FX' AND target_year = 2026")
    backup_id = backup_of(out.job_id)
    with contextlib.closing(sign_in("tom.techlead")) as c:
        listing = c.get(f"{DASH}/backups").text
        page = c.get(f"{DASH}/backups/{backup_id}").text
    assert backup_id in listing and backup_id in page
    assert "Greta" not in listing + page and "Moreau" not in listing + page  # the old note is in the backup
    assert "Keep longer" in page and "Undo the change" in page


def test_expiry_one_reminder_keep_longer_and_housekeeping(db):
    with switched(can_change_rows="on", ask_approval="off", keep_backups_days="10"):
        out = ask_change("UPDATE dbo.DESK_TARGETS SET target_trades = 2510 WHERE desk_code = 'FI' AND target_year = 2026")
    backup_id = backup_of(out.job_id)
    b = backups.info(backup_id)
    now = dt.datetime.now(dt.timezone.utc)
    assert dt.timedelta(days=9) < b["expires"] - now < dt.timedelta(days=11)

    did = backups.housekeeping(now)  # more than a week left: nothing yet
    assert backup_id not in did["reminded"] and backup_id not in did["deleted"]
    soon = b["expires"] - dt.timedelta(days=6)
    did = backups.housekeeping(soon)
    assert backup_id in did["reminded"]
    reminder = wait_for(lambda: [m for m in mails("backups about to expire")
                                 if backup_id in mail_text(m["ID"])], 30)
    assert {a["Address"] for m in reminder for a in m["To"]} >= {"ana.approver@example.com"}
    assert backup_id not in backups.housekeeping(soon)["reminded"]  # one mail, not one a day

    new = backups.keep_longer(MANAGER, backup_id, "still checking the targets", days=30)
    assert new > b["expires"]
    assert backup_id not in backups.housekeeping(b["expires"] + dt.timedelta(days=1))["deleted"]
    did = backups.housekeeping(new + dt.timedelta(minutes=1))
    assert backup_id in did["deleted"]
    gone = backups.info(backup_id)
    assert gone["deleted"]
    with pytest.raises(Refused) as no:
        backups.load(backup_id)
    assert no.value.code == "BACKUP_GONE"
    with pytest.raises(Refused) as no:
        changes.request_undo(MANAGER, backup_id, "too late")
    assert no.value.code == "BACKUP_GONE"
    assert store.one("SELECT count(*) AS n FROM backup_events WHERE backup_id = %s AND event = 'deleted'",
                     (backup_id,))["n"] == 1

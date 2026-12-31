"""Milestone 11: roles and the change switches on the settings page.

Done when: a switch can't give more power than the login, and every switch change is recorded.
"""
import pytest

from part2 import AGENT, ASKER, MANAGER, SOURCE, TECH_LEAD, VIEWER, WHY, switch, switched
from safe_query import service, store, switches, templates
from safe_query.contract import AskRequest
from safe_query.reasons import Refused
from safe_query.signin import Identity

ORACLE = "oracle_trades"


def test_the_defaults_read_on_and_change_off():
    for name in ("can_read_data", "can_read_definitions", "ask_approval", "take_backup"):
        assert switches.on(AGENT, SOURCE, name), name
    for name in ("can_add_rows", "can_change_rows", "can_delete_rows", "can_change_tables"):
        assert not switches.on(AGENT, SOURCE, name), name
    assert switches.number(AGENT, SOURCE, "approvals_needed") == 2
    assert switches.number(AGENT, SOURCE, "keep_backups_days") == 30
    assert switches.number(AGENT, SOURCE, "approval_hours") == 24


def test_the_settings_page_greys_out_what_the_login_cant_do():
    page = {s["name"]: s for s in switches.for_page(AGENT, SOURCE)["switches"]}
    for name in ("can_add_rows", "can_change_rows", "can_delete_rows"):
        assert page[name]["allowed"], name  # the change login can insert, update and delete DESK_TARGETS
    assert not page["can_change_tables"]["allowed"]  # there is no "change structure" login at all
    assert "no login" in page["can_change_tables"]["why_not"]
    oracle = {s["name"]: s for s in switches.for_page("test-agent", ORACLE)["switches"]}
    for name in ("can_add_rows", "can_change_rows", "can_delete_rows", "can_change_tables"):
        assert not oracle[name]["allowed"] and not oracle[name]["on"], name


def test_a_switch_cant_give_more_power_than_the_login():
    with pytest.raises(Refused) as no:
        switch("can_change_tables", "on")
    assert no.value.code == "SWITCH_ABOVE_LOGIN"
    with pytest.raises(Refused) as no:
        switch("can_delete_rows", "on", agent="test-agent", source=ORACLE)
    assert no.value.code == "SWITCH_ABOVE_LOGIN"
    assert not switches.on(AGENT, SOURCE, "can_change_tables")
    # Even a value written past the rules stays off: on() asks the login every time.
    store.execute("INSERT INTO settings (agent, source, switch, value, changed_by, why) VALUES "
                  "(%s, %s, 'can_change_tables', 'on', 'tests@example.com', 'written past the rules')", (AGENT, SOURCE))
    try:
        assert not switches.on(AGENT, SOURCE, "can_change_tables")
    finally:
        store.execute("INSERT INTO settings (agent, source, switch, value, changed_by, why) VALUES "
                      "(%s, %s, 'can_change_tables', 'off', 'tests@example.com', 'back')", (AGENT, SOURCE))


def test_only_managers_change_switches_with_a_reason():
    for who in (TECH_LEAD, VIEWER, Identity("agent", AGENT)):
        with pytest.raises(Refused) as no:
            switches.set_switch(who, AGENT, SOURCE, "can_change_rows", "on", "trying")
        assert no.value.code == "NOT_ALLOWED"
    with pytest.raises(Refused) as no:
        switches.set_switch(MANAGER, AGENT, SOURCE, "can_change_rows", "on", "")
    assert no.value.code == "REASON_NEEDED"
    with pytest.raises(Refused) as no:
        switches.set_switch(MANAGER, AGENT, SOURCE, "approval_hours", "500", "too long")
    assert no.value.code == "LIMIT_ABOVE_CEILING"
    with pytest.raises(Refused):
        switches.set_switch(MANAGER, AGENT, SOURCE, "approvers", "no-such-list", "unknown list")


def test_every_switch_change_is_recorded():
    before = store.one("SELECT max(audit_id) AS n FROM audit_log")["n"] or 0
    with switched(can_change_rows="on"):
        assert switches.on(AGENT, SOURCE, "can_change_rows")
        row = store.one("SELECT * FROM settings WHERE agent = %s AND source = %s AND switch = 'can_change_rows' "
                        "ORDER BY setting_id DESC LIMIT 1", (AGENT, SOURCE))
        assert row["value"] == "on" and row["changed_by"] == "mia.manager@example.com" and row["why"] == "part 2 test"
    audit = store.query("SELECT event, status, responsible FROM audit_log WHERE audit_id > %s AND "
                        "event = 'switch changed' ORDER BY audit_id", (before,))
    assert [a["status"] for a in audit][-2:] == ["can_change_rows=on", "can_change_rows=off"]
    assert all(a["responsible"] == "mia.manager@example.com" for a in audit)


def test_the_read_switches_are_real():
    with switched(can_read_data="off"):
        out = service.ask(ASKER, AskRequest(question="How many desk targets are there?", why=WHY, source=SOURCE,
                                            tables=["dbo.DESK_TARGETS"]))
        assert out.status == "refused" and out.reason_code == "SWITCHED_OFF"
        profile = templates.run(AGENT, SOURCE, "column_profile", {"table": "dbo.DESK_TARGETS",
                                                                  "column": "target_year"})
        assert profile.status == "refused" and profile.reason_code == "SWITCHED_OFF"
        # Structure is not data: the table list still works.
        listing = templates.run(AGENT, SOURCE, "list_objects", {})
        assert listing.status == "answered"
    with switched(can_read_definitions="off"):
        out = templates.run(AGENT, SOURCE, "get_definition", {"object": "dbo.DESK_TARGETS"})
        assert out.status == "refused" and out.reason_code == "SWITCHED_OFF"

"""Milestone 4: the ready-made templates, with the definition scan.

Done when: the templates work on the sample database, a private column's profile
shows no real values, and a made-up password in a procedure is hidden.
"""
import pytest

from safe_query import store, templates

from conftest import SOURCE, assert_nothing_private

KB = "knowledge-base-agent"


def tpl(name, agent=KB, **params):
    return templates.run(agent, SOURCE, name, params)


def test_list_objects():
    out = tpl("list_objects")
    assert out.status == "answered", out.reason
    names = {(r["object_name"], r["object_type"]) for r in out.rows}
    assert {("TRADES", "TABLE"), ("CLIENTS", "TABLE"), ("DESKS", "TABLE"), ("VW_DESK_TRADES", "VIEW"),
            ("USP_DESK_TOTALS", "PROCEDURE"), ("USP_OLD_PRICE_LOAD", "PROCEDURE"),
            ("FN_TRADE_VALUE", "FUNCTION")} <= names
    assert out.next_page is None


def test_list_objects_in_pages():
    from safe_query import limits
    try:
        limits.set_limit(KB, SOURCE, "structure_page", 3, "manager@example.com", "test paging")
        first, second, third = tpl("list_objects"), tpl("list_objects", page=2), tpl("list_objects", page=3)
        assert len(first.rows) == 3 and first.next_page == 2
        assert len(second.rows) == 3 and second.next_page == 3
        assert third.next_page is None
        seen = [r["object_name"] for r in first.rows + second.rows + third.rows]
    finally:
        limits.set_limit(KB, SOURCE, "structure_page", 500, "manager@example.com", "back to default")
    assert len(seen) == len(set(seen)) == len(tpl("list_objects").rows) <= 9


def test_list_objects_shows_only_what_the_role_may_see():
    out = tpl("list_objects", agent="desks-only-agent")
    assert [r["object_name"] for r in out.rows] == ["DESKS"]


def test_describe_table():
    out = tpl("describe_table", table="dbo.TRADES")
    assert out.status == "answered", out.reason
    cols = {r["column_name"]: r for r in out.rows}
    assert list(cols)[:3] == ["trade_id", "client_id", "desk_code"]
    assert cols["trade_id"]["is_primary_key"] == 1 and cols["price"]["data_type"] == "decimal"
    assert cols["notes"]["label"] == "not_sure" and cols["trade_id"]["label"] == "safe"
    assert "row count: 20000" in out.notes


def test_describe_table_outside_the_role_is_refused():
    out = tpl("describe_table", agent="desks-only-agent", table="dbo.CLIENTS")
    assert out.status == "refused" and out.reason_code == "TABLE_NOT_ALLOWED"


def test_names_can_not_smuggle_sql():
    out = tpl("describe_table", table="dbo.TRADES'; DROP TABLE dbo.TRADES; --")
    assert out.status == "refused"


def test_get_definition_of_a_view_procedure_and_function():
    for name, kind in [("dbo.VW_DESK_TRADES", "VIEW"), ("dbo.USP_DESK_TOTALS", "PROCEDURE"),
                       ("dbo.FN_TRADE_VALUE", "FUNCTION")]:
        out = tpl("get_definition", object=name)
        assert out.status == "answered", out.reason
        assert kind in out.rows[0]["object_type"] and "CREATE" in out.rows[0]["definition"].upper()


def test_get_definition_of_a_table_is_its_ddl():
    out = tpl("get_definition", object="dbo.TRADES")
    ddl = out.rows[0]["definition"]
    assert ddl.startswith("CREATE TABLE dbo.TRADES") and "PRIMARY KEY (trade_id)" in ddl
    assert "FOREIGN KEY (client_id) REFERENCES dbo.CLIENTS (client_id)" in ddl


def test_a_made_up_password_in_a_procedure_is_hidden():
    out = tpl("get_definition", object="dbo.USP_OLD_PRICE_LOAD")
    text = out.rows[0]["definition"]
    for secret in ("Made-Up-Old-Pw-1999", "MADEUP-KEY-7f3a9c2e5b8d4f1a6c0e9b2d7a4f8c1e", "Greta Moreau",
                   "greta.moreau@example.com", "Hugo Lindqvist"):
        assert secret not in text, f"{secret} was not hidden"
    assert {"password", "key", "person name", "email address"} <= set(out.hidden)
    assert "USP_OLD_PRICE_LOAD" in text and "SELECT @owner" in text  # the code itself stays readable
    row = store.one("SELECT result_summary FROM audit_log WHERE job_id = %s AND event = 'finished'", (out.job_id,))
    assert "password" in row["result_summary"] and "Made-Up" not in row["result_summary"]


def test_a_failed_scan_returns_no_definition(monkeypatch):
    from safe_query import secret_scan

    def broken(text):
        raise secret_scan.ScanFailed("broken")
    monkeypatch.setattr(secret_scan, "scan", broken)
    out = tpl("get_definition", object="dbo.USP_OLD_PRICE_LOAD")
    assert out.status == "failed" and out.reason_code == "SCAN_FAILED" and out.rows == []


def test_relationships():
    out = tpl("relationships")
    pairs = {(r["from_table"], r["from_column"], r["to_table"], r["to_column"]) for r in out.rows}
    assert {p for p in pairs if p[0] == "TRADES"} == {("TRADES", "client_id", "CLIENTS", "client_id"),
                                                     ("TRADES", "desk_code", "DESKS", "desk_code")}
    only_desks = tpl("relationships", agent="desks-only-agent")
    assert only_desks.rows == []  # the other end is outside the role


def test_profile_of_a_safe_column_shows_its_few_values():
    out = tpl("column_profile", table="dbo.TRADES", column="desk_code")
    p = out.rows[0]
    assert p["label"] == "safe" and p["distinct_values"] == 4 and p["empty_values"] == 0
    assert {v["value"] for v in p["values"]} == {"EQ", "FX", "FI", "CM"}
    assert p["patterns"] == ["all are 2 capital letters"]


def test_profile_of_a_private_column_shows_no_real_values(private_values):
    for column in ("client_name", "email", "phone"):
        out = tpl("column_profile", table="dbo.CLIENTS", column=column)
        assert out.status == "answered", out.reason
        p = out.rows[0]
        assert p["label"] == "private" and p["distinct_values"] == 60
        assert "values" not in p and "smallest" not in p and "largest" not in p
        assert_nothing_private([[str(v) for v in p.values()]], private_values)
    email = tpl("column_profile", table="dbo.CLIENTS", column="email").rows[0]
    assert email["patterns"] == ["all look like emails"]


def test_profile_of_a_not_sure_column_shows_only_a_summary():
    p = tpl("column_profile", table="dbo.TRADES", column="notes").rows[0]
    assert p["label"] == "not_sure" and "values" not in p and p["empty_values"] > 19000


def test_templates_are_recorded():
    out = tpl("describe_table", table="dbo.DESKS")
    rows = store.query("SELECT event, template, status FROM audit_log WHERE job_id = %s ORDER BY audit_id",
                       (out.job_id,))
    assert rows == [{"event": "received", "template": "describe_table", "status": "received"},
                    {"event": "finished", "template": "describe_table", "status": "answered"}]
    steps = {s["step"] for s in store.query("SELECT step FROM step_events WHERE job_id = %s", (out.job_id,))}
    assert steps == {1, 3, 5}  # steps 2 and 4 are skipped: no agent writes a template's query


def test_templates_go_through_the_guardrails():
    out = tpl("describe_table", table="dbo.DESKS")
    assert [c.number for c in out.checks] == list(range(1, 11)) and all(c.passed for c in out.checks)


def test_unknown_template_is_refused():
    assert tpl("drop_everything").reason_code == "UNKNOWN_TEMPLATE"

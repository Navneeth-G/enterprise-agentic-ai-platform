"""Milestone 3: masking in the query, the final PII check, the audit log that can only
be added to, and the limits with their ceilings.

Done when: no made-up private value ever comes back, TOO_BIG works, and an old audit
record can't be changed.
"""
import os

import psycopg
import pytest
from azure.core.exceptions import ResourceExistsError

from safe_query import audit, labels, limits, pii, runner, store
from safe_query.reasons import Refused

from conftest import MADE_UP_PASSWORDS, SOURCE, assert_nothing_private, pg_admin, pg_app


def run(sql, agent="test-agent", **kw):
    return runner.run(agent, SOURCE, sql, **kw)


# --- no private value ever comes back ------------------------------------------------
PRIVATE_QUERIES = [
    "SELECT TOP 5 client_name FROM dbo.CLIENTS",                                       # directly
    "SELECT TOP 5 client_name AS n, email AS e, phone AS p FROM dbo.CLIENTS",          # renamed
    "SELECT MAX(client_name) AS m, MIN(email) AS e FROM dbo.CLIENTS",                  # inside max and min
    "SELECT TOP 5 client_name + ' / ' + segment AS x FROM dbo.CLIENTS",                 # joined to other text
    "SELECT TOP 5 CONCAT(segment, '-', email) AS x FROM dbo.CLIENTS",
    "SELECT TOP 5 UPPER(SUBSTRING(client_name, 1, 4)) AS x FROM dbo.CLIENTS",
    "WITH c AS (SELECT client_name AS who FROM dbo.CLIENTS) SELECT TOP 5 c.who FROM c",  # through a CTE
    "SELECT TOP 5 s.n FROM (SELECT phone AS n FROM dbo.CLIENTS) AS s",                 # through a subquery
    "SELECT TOP 2 segment AS x FROM dbo.CLIENTS UNION ALL SELECT TOP 2 email FROM dbo.CLIENTS",  # union
    "SELECT TOP 5 t.trade_id, (SELECT TOP 1 c.client_name FROM dbo.CLIENTS AS c WHERE c.client_id = t.client_id) AS who "
    "FROM dbo.TRADES AS t",                                                             # correlated subquery
    "SELECT TOP 5 CASE WHEN client_name LIKE 'A%' THEN client_name ELSE 'other' END AS x FROM dbo.CLIENTS",
    "SELECT TOP 5 c.client_name, COUNT(*) AS trades FROM dbo.TRADES AS t JOIN dbo.CLIENTS AS c "
    "ON c.client_id = t.client_id GROUP BY c.client_name ORDER BY trades DESC",           # architecture section 15
    "SELECT STRING_AGG(client_name, ',') AS names FROM dbo.CLIENTS",
    "SELECT TOP 5 notes FROM dbo.TRADES WHERE notes LIKE '%call%'",                    # a "not sure" column
]


@pytest.mark.parametrize("sql", PRIVATE_QUERIES)
def test_no_private_value_comes_back(sql, private_values):
    out = run(sql)
    assert out.status == "answered", (out.reason_code, out.reason)
    assert out.rows, "expected rows"
    assert_nothing_private(out.rows, private_values)
    assert out.masked_columns


def test_masked_names_still_group_correctly():
    out = run(PRIVATE_QUERIES[11])
    assert [r[0] for r in out.rows] == ["***"] * 5
    assert all(isinstance(r[1], int) and r[1] > 300 for r in out.rows)  # real counts per client


def test_private_columns_can_still_be_counted():
    out = run("SELECT COUNT(DISTINCT client_name) AS names, COUNT(email) AS emails FROM dbo.CLIENTS")
    assert out.rows == [[60, 60]] and out.masked_columns == []


def test_safe_columns_come_back_as_they_are():
    out = run("SELECT TOP 3 desk_code, desk_name FROM dbo.DESKS ORDER BY desk_code")
    assert out.rows == [["CM", "Commodities"], ["EQ", "Equities"], ["FI", "Fixed income"]]


def test_unknown_private_looking_column_is_masked_from_the_start():
    label_of = labels.label_function(SOURCE)
    assert label_of("dbo", "NEW_TABLE", "customer_email") == "private"
    assert label_of("dbo", "NEW_TABLE", "amount") == "not_sure"


def test_final_pii_check_catches_what_slipped_through(private_values):
    # A person marks the notes column safe by mistake: step 3 no longer masks it, step 6 still catches values.
    labels.set_label(SOURCE, "dbo.TRADES", "notes", "safe", "person", confirmed_by="test-person@example.com")
    try:
        out = run("SELECT TOP 5 trade_id, notes FROM dbo.TRADES WHERE notes LIKE '%call back%' OR notes LIKE '%@%' "
                  "ORDER BY trade_id")
        assert out.status == "answered"
        notes = [r[1] for r in out.rows]
        assert any("***" in n for n in notes)
        assert not any("5550 1234" in n or "@example.com" in n for n in notes), notes
        assert "notes" in out.masked_columns
    finally:
        labels.set_label(SOURCE, "dbo.TRADES", "notes", "not_sure", "person", confirmed_by="test-person@example.com")


def test_pii_check_failure_returns_no_data(monkeypatch):
    def broken(text):
        raise pii.PiiCheckFailed("broken")
    monkeypatch.setattr(pii, "find", broken)
    out = run("SELECT TOP 3 desk_code, desk_name FROM dbo.DESKS")
    assert out.status == "failed" and out.reason_code == "PII_CHECK_FAILED" and out.rows == []


def test_database_errors_hide_private_values():
    out = run("SELECT TOP 1 c.client_id FROM dbo.CLIENTS AS c WHERE CAST(c.client_name AS INT) = 1")
    assert out.status == "failed" and out.reason_code == "DATABASE_ERROR"
    assert "Conversion failed" in out.writer_feedback
    for name in ("Alma", "Vandermolen", "Okafor"):
        assert name not in out.writer_feedback and name not in (out.reason or "")


# --- TOO_BIG --------------------------------------------------------------------------
def test_too_many_records_is_too_big(private_values):
    out = run("SELECT trade_id, desk_code, client_id FROM dbo.TRADES")
    assert out.status == "refused" and out.reason_code == "TOO_BIG"
    assert out.would_be_rows == 20000 and len(out.rows) == 5
    assert "20000" in out.reason


def test_too_big_preview_is_masked(private_values):
    out = run("SELECT client_name, segment FROM dbo.CLIENTS")
    assert out.reason_code == "TOO_BIG" and out.would_be_rows == 60 and len(out.rows) == 5
    assert_nothing_private(out.rows, private_values)


def test_too_many_summary_rows_is_too_big():
    out = run("SELECT trade_date, COUNT(*) AS n FROM dbo.TRADES GROUP BY trade_date")
    assert out.reason_code == "TOO_BIG" and out.would_be_rows == 731


def test_asking_for_far_more_rows_than_the_limit_is_too_big():
    out = run("SELECT TOP 5000 trade_id FROM dbo.TRADES ORDER BY trade_id")
    assert out.reason_code == "TOO_BIG" and out.would_be_rows == 5000


def test_small_enough_answers_come_back():
    out = run("SELECT desk_code, COUNT(*) AS n FROM dbo.TRADES GROUP BY desk_code")
    assert out.status == "answered" and len(out.rows) == 4


# --- limits and ceilings ------------------------------------------------------------------
def test_a_limit_can_not_go_above_its_ceiling():
    with pytest.raises(Refused) as no:
        limits.set_limit("limits-test-agent", SOURCE, "summary_rows", 50000, "manager@example.com", "test")
    assert no.value.code == "LIMIT_ABOVE_CEILING"


def test_the_manager_can_raise_a_limit_up_to_the_ceiling():
    sql = "SELECT trade_date, COUNT(*) AS n FROM dbo.TRADES GROUP BY trade_date"
    try:
        limits.set_limit("limits-test-agent", SOURCE, "summary_rows", 1000, "manager@example.com", "test raise")
        out = runner.run("limits-test-agent", SOURCE, sql)
        assert out.status == "answered" and len(out.rows) == 731
    finally:
        limits.set_limit("limits-test-agent", SOURCE, "summary_rows", 100, "manager@example.com", "back to default")
    assert runner.run("limits-test-agent", SOURCE, sql).reason_code == "TOO_BIG"
    changes = store.query("SELECT changed_by, why FROM settings WHERE agent = 'limits-test-agent' "
                          "ORDER BY setting_id DESC LIMIT 2")
    assert [c["why"] for c in changes] == ["back to default", "test raise"]


# --- the audit log ------------------------------------------------------------------------
def test_every_request_and_step_is_recorded():
    out = run("SELECT TOP 2 c.client_id FROM dbo.CLIENTS AS c WHERE c.client_name = 'Greta Moreau'",
              request="Show the id of client Greta Moreau", why="test")
    rows = store.query("SELECT * FROM audit_log WHERE job_id = %s ORDER BY audit_id", (out.job_id,))
    assert [r["event"] for r in rows] == ["received", "finished"]
    finished = rows[1]
    assert finished["status"] == "answered" and finished["rows_returned"] == 1
    assert "Greta" not in str(rows), "a private value in the request reached the audit log"
    assert "'?'" in finished["query"]
    steps = store.query("SELECT step, decision FROM step_events WHERE job_id = %s ORDER BY event_id", (out.job_id,))
    assert [s["step"] for s in steps] == [1, 3, 5, 6]


def test_refused_requests_are_recorded_too():
    out = run("DELETE FROM dbo.TRADES WHERE trade_id = 1")
    row = store.one("SELECT status, reason_code FROM audit_log WHERE job_id = %s AND event = 'finished'", (out.job_id,))
    assert row == {"status": "refused", "reason_code": "NOT_READ_ONLY"}


@pytest.mark.parametrize("connect", [pg_app, pg_admin], ids=["safe query's login", "database admin"])
@pytest.mark.parametrize("change", [
    "UPDATE safe_query.audit_log SET status = 'answered' WHERE audit_id = (SELECT min(audit_id) FROM safe_query.audit_log)",
    "DELETE FROM safe_query.audit_log WHERE audit_id = (SELECT min(audit_id) FROM safe_query.audit_log)",
    "TRUNCATE safe_query.audit_log",
    "UPDATE safe_query.step_events SET decision = 'yes'",
    "DELETE FROM safe_query.settings",
])
def test_an_old_audit_record_can_not_be_changed(connect, change):
    run("SELECT TOP 1 desk_code FROM dbo.DESKS")
    with connect() as conn:
        with pytest.raises(psycopg.Error) as err:
            conn.execute(change)
    assert any(w in str(err.value) for w in ("permission denied", "can only be added to", "cannot truncate"))


def test_nothing_runs_without_a_record(monkeypatch):
    from safe_query import connectors

    def no_db(*a, **k):
        raise RuntimeError("audit database is down")
    called = []
    monkeypatch.setattr(audit.store, "one", no_db)
    monkeypatch.setattr(connectors.get(SOURCE), "start", lambda *a, **k: called.append(1))
    out = run("SELECT TOP 1 desk_code FROM dbo.DESKS")
    assert out.status == "failed" and out.reason_code == "AUDIT_UNAVAILABLE" and not called


def test_audit_copy_goes_to_storage_that_can_not_be_changed():
    out = run("SELECT TOP 1 desk_code FROM dbo.DESKS")
    audit.copy_pending()
    rows = store.query("SELECT c.blob_name FROM audit_copies c JOIN audit_log a USING (audit_id) WHERE a.job_id = %s",
                       (out.job_id,))
    assert len(rows) == 2
    container = audit._container()
    blob = container.get_blob_client(rows[0]["blob_name"])
    assert out.job_id in blob.download_blob().readall().decode()
    with pytest.raises(ResourceExistsError):
        container.upload_blob(rows[0]["blob_name"], "rewritten history", overwrite=False)


def test_no_record_holds_a_password():
    secrets = [os.environ[k] for k in MADE_UP_PASSWORDS if os.environ.get(k)]
    assert secrets
    with pg_admin() as conn:
        for table in ("audit_log", "step_events", "settings", "query_jobs", "column_labels", "stop_events"):
            text = str(conn.execute(f"SELECT * FROM safe_query.{table}").fetchall())
            for secret in secrets:
                assert secret not in text, f"a password was found in {table}"

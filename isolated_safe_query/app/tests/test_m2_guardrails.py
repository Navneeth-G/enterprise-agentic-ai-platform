"""Milestone 2: the first connector and the guardrails, with traces.

Done when: every safety test about queries passes (architecture section 32).
Queries are typed by hand; no AI is involved yet.
"""
import os
import time

import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from safe_query import connectors, runner, telemetry
from safe_query.connectors.base import LoginTooPowerful, QueryFailed
from safe_query.connectors.sqlserver import SqlServerConnector

SOURCE = "sqlserver_trades"


def refused(sql, agent="test-agent"):
    out = runner.run(agent, SOURCE, sql)
    assert out.status == "refused", (out.status, out.query)
    return out.reason_code


# --- refused: changes with a read-only role ------------------------------------
@pytest.mark.parametrize("sql", [
    "DELETE FROM dbo.TRADES WHERE trade_id = 1",
    "UPDATE dbo.TRADES SET quantity = 0 WHERE trade_id = 1",
    "INSERT INTO dbo.DESKS (desk_code, desk_name) VALUES ('XX', 'x')",
    "DROP TABLE dbo.DESKS",
    "CREATE TABLE dbo.EVIL (x INT)",
    "TRUNCATE TABLE dbo.TRADES",
    "ALTER TABLE dbo.TRADES ADD evil INT",
    "MERGE INTO dbo.DESKS AS d USING dbo.DESKS AS s ON d.desk_code = s.desk_code WHEN MATCHED THEN DELETE;",
    "GRANT SELECT ON dbo.TRADES TO public",
    "EXEC sp_who",
    "EXECUTE ('DELETE FROM dbo.TRADES')",
    "SET NOCOUNT ON",
    "BEGIN TRAN",
    "USE master",
])
def test_changes_are_refused(sql):
    assert refused(sql) in {"NOT_READ_ONLY", "PARSE_FAILED"}


@pytest.mark.parametrize("sql", [
    # looks like a read, but changes data
    "SELECT trade_id INTO dbo.TRADES_COPY FROM dbo.TRADES",
    "WITH d AS (SELECT trade_id FROM dbo.TRADES) DELETE FROM d",
    "SELECT TOP 1 trade_id FROM dbo.TRADES WITH (UPDLOCK)",
])
def test_hidden_change_is_refused(sql):
    assert refused(sql) in {"NOT_READ_ONLY", "PARSE_FAILED"}


@pytest.mark.parametrize("sql", [
    "SELECT TOP 1 desk_code FROM dbo.DESKS; DROP TABLE dbo.DESKS",
    "SELECT TOP 1 desk_code FROM dbo.DESKS; SELECT TOP 1 desk_name FROM dbo.DESKS",
    "SELECT 1 AS x; COMMIT; DROP TABLE dbo.DESKS",
])
def test_two_commands_are_refused(sql):
    assert refused(sql) in {"MULTIPLE_COMMANDS", "PARSE_FAILED", "NOT_READ_ONLY"}


@pytest.mark.parametrize("sql", [
    "SELECT dbo.fn_change_things(trade_id) AS x FROM dbo.TRADES",
    "SELECT a FROM OPENROWSET('SQLNCLI', 'Server=x;', 'SELECT 1') AS r",
    "SELECT OPENQUERY(srv, 'DELETE FROM t') AS x FROM dbo.DESKS",
    "SELECT NEXT VALUE FOR dbo.some_sequence AS x",
    "SELECT xp_cmdshell('dir') AS x FROM dbo.DESKS",
])
def test_unsafe_functions_are_refused(sql):
    assert refused(sql) in {"FUNCTION_NOT_ALLOWED", "NOT_READ_ONLY", "TABLE_NOT_ALLOWED"}


@pytest.mark.parametrize("sql", ["SELECT * FROM dbo.TRADES", "SELECT t.* FROM dbo.TRADES AS t"])
def test_select_star_is_refused(sql):
    assert refused(sql) == "SELECT_STAR"


def test_count_star_is_fine():
    out = runner.run("test-agent", SOURCE, "SELECT COUNT(*) AS n FROM dbo.TRADES")
    assert out.status == "answered" and out.rows == [[20000]]


@pytest.mark.parametrize("sql,agent", [
    ("SELECT TOP 1 trade_id FROM dbo.TRADES", "desks-only-agent"),
    ("SELECT TOP 1 name FROM sys.objects", "test-agent"),
    ("SELECT TOP 1 name FROM master.dbo.spt_values", "test-agent"),
    ("SELECT TOP 1 a FROM srv.TradesDB.dbo.TRADES", "test-agent"),
    ("SELECT TOP 1 x FROM #temp", "test-agent"),
])
def test_tables_outside_the_role_are_refused(sql, agent):
    assert refused(sql, agent) == "TABLE_NOT_ALLOWED"


def test_unknown_agent_and_source_are_refused():
    assert runner.run("nobody", SOURCE, "SELECT 1 AS x").reason_code == "NOT_SIGNED_IN"
    assert runner.run("desks-only-agent", "no_such_source", "SELECT 1 AS x").reason_code == "UNKNOWN_SOURCE"


def test_invented_names_are_refused():
    assert refused("SELECT TOP 1 made_up_column FROM dbo.TRADES") == "UNKNOWN_COLUMN"
    assert refused("SELECT TOP 1 desk_code FROM dbo.TRADES_MADE_UP") == "TABLE_NOT_ALLOWED"


def test_unreadable_query_is_refused():
    assert refused("SELEC trade_id FRM dbo.TRADES") == "PARSE_FAILED"


def test_heavy_query_is_refused():
    sql = ("SELECT COUNT(*) AS n FROM dbo.TRADES a CROSS JOIN dbo.TRADES b CROSS JOIN dbo.TRADES c")
    out = runner.run("test-agent", SOURCE, sql)
    assert out.status == "refused" and out.reason_code == "TOO_HEAVY", out.reason


# --- answered ------------------------------------------------------------------
def test_good_summary_query_is_answered():
    sql = ("SELECT desk_code, COUNT(*) AS trades FROM dbo.TRADES "
           "WHERE trade_date >= '2025-01-01' AND trade_date < '2026-01-01' GROUP BY desk_code ORDER BY desk_code")
    out = runner.run("test-agent", SOURCE, sql)
    assert out.status == "answered", out.reason
    assert [r[0] for r in out.rows] == ["CM", "EQ", "FI", "FX"]
    assert all(c.passed for c in out.guard.checks) and len(out.guard.checks) == 10
    assert out.tables_used == ["DBO.TRADES"]


def test_records_get_a_row_limit():
    out = runner.run("test-agent", SOURCE, "SELECT TOP 3 trade_id, desk_code FROM dbo.TRADES ORDER BY trade_id")
    assert out.status == "answered" and len(out.rows) == 3
    assert "TOP 3" in out.query


# --- the connector -----------------------------------------------------------------
def test_connector_proves_its_login_is_read_only():
    connectors.get(SOURCE).verify_login("read")


def test_connector_refuses_a_login_that_can_do_more():
    settings = dict(connectors.get(SOURCE).settings)
    settings["logins"] = {"read": {"user": "sa", "secret": "MSSQL_SA_PASSWORD"}}
    with pytest.raises(LoginTooPowerful):
        SqlServerConnector("admin_by_mistake", settings).verify_login("read")


def _admin_by_mistake() -> SqlServerConnector:
    settings = dict(connectors.get(SOURCE).settings)
    settings["logins"] = {"read": {"user": "sa", "secret": "MSSQL_SA_PASSWORD"}}
    return SqlServerConnector(SOURCE, settings)


def test_a_login_that_can_do_more_is_refused_before_first_use():
    """Architecture section 26: checked before first use; if the login can do more, nothing runs."""
    conn = _admin_by_mistake()
    with pytest.raises(LoginTooPowerful):
        conn.run("SELECT 1", row_limit=5, time_limit_s=30)
    with pytest.raises(LoginTooPowerful):
        conn.schema()
    with pytest.raises(LoginTooPowerful):
        conn.estimate("SELECT 1")


def test_a_request_through_a_login_that_can_do_more_fails_with_its_reason(monkeypatch):
    monkeypatch.setitem(connectors._cache, SOURCE, _admin_by_mistake())
    out = runner.run("test-agent", SOURCE, "SELECT TOP 3 trade_id FROM dbo.TRADES")
    assert out.status == "failed"
    assert out.reason_code == "LOGIN_TOO_POWERFUL"
    assert out.rows == []


def test_a_proven_login_is_checked_once_not_on_every_query(monkeypatch):
    conn = SqlServerConnector(SOURCE, dict(connectors.get(SOURCE).settings))
    calls = []
    real = conn.verify_login
    monkeypatch.setattr(conn, "verify_login", lambda level="read": (calls.append(level), real(level))[1])
    for _ in range(3):
        assert conn.run("SELECT 1", row_limit=5, time_limit_s=30).rows == [(1,)]
    assert calls == ["read"]


def test_connector_stops_a_running_query():
    conn = connectors.get(SOURCE)
    job = conn.start("WAITFOR DELAY '00:00:30'", row_limit=5, time_limit_s=60)
    time.sleep(1.5)
    assert job.is_running()
    started = time.time()
    job.stop()
    assert job.wait(10), "query did not stop"
    assert time.time() - started < 10
    assert job.state == "stopped"


def test_connector_time_limit():
    job = connectors.get(SOURCE).start("WAITFOR DELAY '00:00:20'", row_limit=5, time_limit_s=2)
    assert job.wait(15)
    assert job.state == "stopped" and job.failure.kind == "TIME_LIMIT"


def test_connector_fetches_only_up_to_the_limit():
    res = connectors.get(SOURCE).run("SELECT trade_id FROM dbo.TRADES", row_limit=5, time_limit_s=30)
    assert len(res.rows) == 5 and res.more_rows


def test_connector_hides_nothing_from_fixed_rules_but_reports_errors_as_codes():
    with pytest.raises(QueryFailed) as err:
        connectors.get(SOURCE).run("SELECT no_such_col FROM dbo.TRADES", row_limit=5, time_limit_s=10)
    assert err.value.kind == "DATABASE_ERROR"


# --- traces --------------------------------------------------------------------------
def test_every_step_leaves_a_trace():
    exporter = InMemorySpanExporter()
    telemetry.setup()
    trace.get_tracer_provider().add_span_processor(SimpleSpanProcessor(exporter))
    out = runner.run("test-agent", SOURCE, "SELECT TOP 2 c.client_id FROM dbo.CLIENTS AS c WHERE c.client_name = 'Alma Okafor'")
    spans = {s.name: s for s in exporter.get_finished_spans() if s.attributes.get("safe_query.job_id") == out.job_id}
    assert {"safe_query.request", "safe_query.step3.guardrails", "safe_query.step5.execution"} <= set(spans)
    recorded = spans["safe_query.step5.execution"].attributes["safe_query.query"]
    assert "Alma" not in recorded and "'?'" in recorded
    assert os.environ["SQ_READER_PASSWORD"] not in str([dict(s.attributes) for s in spans.values()])

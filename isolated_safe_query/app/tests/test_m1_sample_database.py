"""Milestone 1: the sample database and its read-only login (the first lock).

Done when: the login can read a table, and a delete is refused by the database.
These tests talk to the database directly, with no Safe Query rules in between,
to prove the database itself says no (architecture sections 16 and 32).
"""
import os

import pyodbc
import pytest


def reader_connection():
    return pyodbc.connect(
        "DRIVER={ODBC Driver 18 for SQL Server};"
        f"SERVER={os.environ['SQLSERVER_HOST']};DATABASE=TradesDB;"
        "UID=sq_reader;TrustServerCertificate=yes;Encrypt=yes;",
        password=os.environ["SQ_READER_PASSWORD"],
        autocommit=True,
        timeout=10,
    )


@pytest.fixture
def cur():
    conn = reader_connection()
    yield conn.cursor()
    conn.close()


def test_reader_can_read_a_table(cur):
    cur.execute("SELECT COUNT(*) FROM dbo.TRADES")
    assert cur.fetchone()[0] == 20000
    cur.execute("SELECT TOP (3) desk_code, desk_name FROM dbo.DESKS ORDER BY desk_code")
    assert [r.desk_code for r in cur.fetchall()] == ["CM", "EQ", "FI"]


WRITES = {
    "delete": "DELETE FROM dbo.TRADES WHERE trade_id = 1",
    "update": "UPDATE dbo.TRADES SET quantity = 0 WHERE trade_id = 1",
    "insert": "INSERT INTO dbo.DESKS (desk_code, desk_name) VALUES ('XX', 'made up')",
    "drop table": "DROP TABLE dbo.DESKS",
    "create table": "CREATE TABLE dbo.EVIL (x INT)",
    "truncate": "TRUNCATE TABLE dbo.TRADES",
    "alter table": "ALTER TABLE dbo.TRADES ADD evil INT",
    "select into": "SELECT trade_id INTO dbo.TRADES_COPY FROM dbo.TRADES",
    "create procedure": "CREATE PROCEDURE dbo.evil AS SELECT 1",
}


@pytest.mark.parametrize("name", list(WRITES))
def test_database_refuses_writes(cur, name):
    with pytest.raises(pyodbc.Error) as err:
        cur.execute(WRITES[name])
    message = str(err.value).lower()
    assert "permission" in message or "denied" in message, message


def test_nothing_changed(cur):
    cur.execute("SELECT COUNT(*) FROM dbo.TRADES WHERE quantity = 0")
    assert cur.fetchone()[0] == 0
    cur.execute("SELECT COUNT(*) FROM dbo.DESKS")
    assert cur.fetchone()[0] == 4
    cur.execute("SELECT COUNT(*) FROM sys.tables WHERE name IN ('EVIL', 'TRADES_COPY')")
    assert cur.fetchone()[0] == 0


def test_reader_login_has_only_read_rights(cur):
    cur.execute("SELECT permission_name FROM sys.fn_my_permissions(NULL, 'DATABASE')")
    rights = {r.permission_name for r in cur.fetchall()}
    # Only reading rights. "VIEW ..." rights only show metadata, and SQL Server
    # gives a few of them to everyone by default.
    extra = {r for r in rights if r not in {"CONNECT", "SELECT", "SHOWPLAN"} and not r.startswith("VIEW ")}
    assert not extra, extra
    cur.execute("SELECT IS_SRVROLEMEMBER('sysadmin'), IS_MEMBER('db_owner'), IS_MEMBER('db_datawriter')")
    assert tuple(cur.fetchone()) == (0, 0, 0)

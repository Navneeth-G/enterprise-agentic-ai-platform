"""Shared test helpers. All data is made up."""
import os

import psycopg
import pyodbc
import pytest

SOURCE = "sqlserver_trades"


def sample_db_admin():
    return pyodbc.connect(
        "DRIVER={ODBC Driver 18 for SQL Server};"
        f"SERVER={os.environ.get('SQLSERVER_HOST', 'sample-sqlserver')};DATABASE=TradesDB;"
        "UID=sa;TrustServerCertificate=yes;Encrypt=yes;",
        password=os.environ["MSSQL_SA_PASSWORD"], autocommit=True, timeout=10)


@pytest.fixture(scope="session")
def private_values():
    """Every made-up private value in the sample database, to prove none ever comes back."""
    conn = sample_db_admin()
    cur = conn.cursor()
    cur.execute("SELECT client_name, email, phone FROM dbo.CLIENTS")
    values = set()
    for row in cur.fetchall():
        values.update(v for v in row if v)
        values.update(row[0].split(" "))  # first and last names on their own
    conn.close()
    return values


def assert_nothing_private(rows, private_values):
    for row in rows:
        for value in row:
            if isinstance(value, str):
                for secret in private_values:
                    assert secret not in value, f"private value leaked: {value!r}"


def pg_admin():
    return psycopg.connect(host=os.environ.get("SAFE_QUERY_DB_HOST", "safe-query-db"), dbname="safe_query",
                           user="postgres", password=os.environ["POSTGRES_PASSWORD"], autocommit=True)


def pg_app():
    return psycopg.connect(host=os.environ.get("SAFE_QUERY_DB_HOST", "safe-query-db"), dbname="safe_query",
                           user="sq_app", password=os.environ["SQ_APP_DB_PASSWORD"], autocommit=True,
                           options="-c search_path=safe_query")


MADE_UP_PASSWORDS = [k for k in ("MSSQL_SA_PASSWORD", "SQ_READER_PASSWORD", "SQ_APP_DB_PASSWORD", "SQ_ORACLE_READER_PASSWORD",
                                 "POSTGRES_PASSWORD")]


# --- the front door (milestone 5) ---------------------------------------------------------
SAFE_QUERY_URL = os.environ.get("SAFE_QUERY_URL", "http://safe-query:8000")
AGENT_SECRETS = {"knowledge-base-agent": "AGENT_SECRET_KNOWLEDGE_BASE", "test-agent": "AGENT_SECRET_TEST",
                 "desks-only-agent": "AGENT_SECRET_DESKS_ONLY", "limits-test-agent": "AGENT_SECRET_LIMITS_TEST", "change-test-agent": "AGENT_SECRET_CHANGE_TEST",
                 "unknown-agent": "AGENT_SECRET_UNKNOWN"}


def token(agent: str) -> str:
    """An agent signs in with the stand-in sign-in service (client credentials, made-up secret)."""
    import json
    import urllib.parse
    import urllib.request

    data = urllib.parse.urlencode({"grant_type": "client_credentials", "client_id": agent,
                                   "client_secret": os.environ[AGENT_SECRETS[agent]]}).encode()
    url = "http://sign-in:8080/realms/safe-query/protocol/openid-connect/token"
    return json.loads(urllib.request.urlopen(url, data, timeout=30).read())["access_token"]


def finished(identity, out, timeout=600):
    """A request may become a background job after 30 seconds (section 20): wait for its result."""
    import time

    from safe_query import service

    end = time.time() + timeout
    while out.status == "running" and time.time() < end:
        time.sleep(2)
        out = service.get(identity, out.job_id)
    return out

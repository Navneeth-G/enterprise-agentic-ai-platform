"""SQL Server connector, with Microsoft's ODBC driver through pyodbc.

Background and stop (build notes section 8): each query runs on its own clean
connection in a worker thread, which cancels its own query. We never use KILL,
because it needs extra rights.
"""
from __future__ import annotations

import threading
import xml.etree.ElementTree as ET

import pyodbc

from .. import secret_store
from .base import Connector, Estimate, LoginTooPowerful, QueryFailed, RunningQuery

BATCH_SIZE = 1000

# Rights each level may have, as SQL Server names them. "VIEW ..." rights only
# show metadata; SQL Server gives some of them to everyone by default.
LEVEL_RIGHTS = {
    "read": {"CONNECT", "SELECT", "SHOWPLAN"},
    "change_rows": {"CONNECT", "SELECT", "SHOWPLAN", "INSERT", "UPDATE", "DELETE"},
    "change_structure": {"CONNECT", "SELECT", "SHOWPLAN", "INSERT", "UPDATE", "DELETE",
                         "ALTER", "CREATE TABLE", "REFERENCES"},
}
SERVER_RIGHTS = {"CONNECT SQL", "VIEW ANY DATABASE"}
POWER_ROLES = ("db_owner", "db_ddladmin", "db_securityadmin", "db_accessadmin", "db_backupoperator")


class SqlServerConnector(Connector):
    kind = "sqlserver"
    dialect = "tsql"
    # Extra harmless SQL Server functions that SQLGlot reads as plain names.
    allowed_functions = frozenset({"DATEPART", "DATENAME", "EOMONTH", "CHARINDEX", "PATINDEX", "SQUARE", "STR"})

    def _connect(self, level: str = "read", timeout_s: float = 0, check: bool = True) -> pyodbc.Connection:
        if check:
            self._check_login(level)  # before first use (architecture section 26)
        login = self.settings["logins"][level]
        trust = "yes" if self.settings.get("trust_server_certificate", True) else "no"
        try:
            conn = pyodbc.connect(
                "DRIVER={ODBC Driver 18 for SQL Server};"
                f"SERVER={self.settings['host']},{self.settings.get('port', 1433)};"
                f"DATABASE={self.database};UID={login['user']};"
                f"Encrypt=yes;TrustServerCertificate={trust};APP=SafeQuery;",
                # fetched at the moment of connecting, kept only in memory
                password=secret_store.fetch(login["secret"]),
                autocommit=(level == "read"),
                timeout=15,
            )
        except secret_store.SecretUnavailable as exc:
            raise QueryFailed("SOURCE_UNAVAILABLE", str(exc)) from None
        except pyodbc.Error as exc:
            raise QueryFailed("SOURCE_UNAVAILABLE", str(exc)) from None
        if timeout_s:
            conn.timeout = max(1, int(timeout_s))
        return conn

    # --- prove the login can do no more than its role -------------------------
    def login_rights(self, level: str = "read") -> dict:
        conn = self._connect(level, check=False)  # reading its own rights is the check itself
        try:
            cur = conn.cursor()
            cur.execute("SELECT permission_name FROM sys.fn_my_permissions(NULL, 'DATABASE')")
            db_rights = {r[0] for r in cur.fetchall()}
            cur.execute("SELECT permission_name FROM sys.fn_my_permissions(NULL, 'SERVER')")
            server_rights = {r[0] for r in cur.fetchall()}
            cur.execute(
                "SELECT DISTINCT p.permission_name FROM sys.database_permissions p "
                "WHERE p.class = 1 AND p.state IN ('G', 'W') AND (p.grantee_principal_id = DATABASE_PRINCIPAL_ID() "
                "OR p.grantee_principal_id IN (SELECT role_principal_id FROM sys.database_role_members "
                "WHERE member_principal_id = DATABASE_PRINCIPAL_ID()))"
            )
            object_rights = {r[0] for r in cur.fetchall()}
            roles = {}
            for role in POWER_ROLES:
                cur.execute("SELECT IS_ROLEMEMBER(?)", role)
                roles[role] = cur.fetchone()[0] == 1
            cur.execute("SELECT IS_SRVROLEMEMBER('sysadmin')")
            roles["sysadmin"] = cur.fetchone()[0] == 1
            return {"database": db_rights, "server": server_rights, "objects": object_rights, "roles": roles}
        finally:
            conn.close()

    def verify_login(self, level: str = "read") -> None:
        rights = self.login_rights(level)
        allowed = LEVEL_RIGHTS[level]
        extra = {r for r in rights["database"] | rights["objects"] if r not in allowed and not r.startswith("VIEW ")}
        extra |= {r for r in rights["server"] if r not in SERVER_RIGHTS and not r.startswith("VIEW ")}
        extra |= {f"role {name}" for name, member in rights["roles"].items() if member}
        if extra:
            raise LoginTooPowerful(
                f"login for {self.source_name}/{level} can do more than its role: {', '.join(sorted(extra))}"
            )

    # --- structure ------------------------------------------------------------
    def schema(self) -> dict[str, dict[str, dict[str, str]]]:
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(
                "SELECT TABLE_SCHEMA, TABLE_NAME, COLUMN_NAME, DATA_TYPE FROM INFORMATION_SCHEMA.COLUMNS "
                "ORDER BY TABLE_SCHEMA, TABLE_NAME, ORDINAL_POSITION"
            )
            out: dict[str, dict[str, dict[str, str]]] = {}
            for sch, table, column, dtype in cur.fetchall():
                out.setdefault(sch, {}).setdefault(table, {})[column] = dtype.upper()
            return out
        finally:
            conn.close()

    # --- estimate without running ---------------------------------------------
    def estimate(self, sql: str) -> Estimate:
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute("SET SHOWPLAN_XML ON")
            try:
                cur.execute(sql)
                plan = cur.fetchone()[0]
            finally:
                cur.execute("SET SHOWPLAN_XML OFF")
        except pyodbc.Error as exc:
            raise QueryFailed("DATABASE_ERROR", str(exc)) from None
        finally:
            conn.close()
        root = ET.fromstring(plan)
        cost = rows = 0.0
        for el in root.iter():
            if el.tag.endswith("StmtSimple"):
                cost += float(el.get("StatementSubTreeCost", 0) or 0)
                rows = max(rows, float(el.get("StatementEstRows", 0) or 0))
        return Estimate(cost=cost, rows=rows)

    # --- run in the background --------------------------------------------------
    def start(self, sql: str, row_limit: int, time_limit_s: float, level: str = "read") -> RunningQuery:
        job = RunningQuery(sql=sql, row_limit=row_limit)
        thread = threading.Thread(target=self._worker, args=(job, time_limit_s, level), daemon=True)
        thread.start()
        return job

    def _worker(self, job: RunningQuery, time_limit_s: float, level: str) -> None:
        conn = None
        try:
            conn = self._connect(level, timeout_s=time_limit_s)  # a clean connection for every query
            cur = conn.cursor()
            job._cancel_hook = cur.cancel
            job.state = "running"
            if job._stop_requested:
                raise QueryFailed(job._stop_kind, "stopped before it started")
            cur.execute(job.sql)
            job.columns = [d[0] for d in cur.description] if cur.description else []
            rows: list[tuple] = []
            while cur.description and len(rows) <= job.row_limit:
                batch = cur.fetchmany(min(BATCH_SIZE, job.row_limit + 1 - len(rows)))
                if not batch:
                    break
                rows.extend(tuple(r) for r in batch)
            job.more_rows = len(rows) > job.row_limit
            job.rows = rows[: job.row_limit]
            if job.more_rows:
                cur.cancel()  # don't read the rest
            job._finish("finished")
        except QueryFailed as exc:
            job.failure = exc
            job._finish("stopped" if exc.kind in ("STOPPED", "TIME_LIMIT") else "failed")
        except pyodbc.Error as exc:
            text = str(exc)
            if job._stop_requested:
                job.failure = QueryFailed(job._stop_kind if job._stop_requested else "STOPPED", text)
                job._finish("stopped")
            elif "HYT00" in text or "timeout" in text.lower():
                job.failure = QueryFailed("TIME_LIMIT", text)
                job._finish("stopped")
            else:
                job.failure = QueryFailed("DATABASE_ERROR", text)
                job._finish("failed")
        except Exception as exc:  # never leave a job hanging
            job.failure = QueryFailed("DATABASE_ERROR", repr(exc))
            job._finish("failed")
        finally:
            job._cancel_hook = None
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    # --- part 2 ------------------------------------------------------------------
    db_errors = (pyodbc.Error,)

    def quote(self, name: str) -> str:
        return "[" + name.replace("]", "]]") + "]"

    def _table(self, table: str) -> str:
        return ".".join(self.quote(p) for p in table.split("."))

    def locking_select(self, table: str, columns: list[str], where_sql: str | None) -> str:
        cols = ", ".join(self.quote(c) for c in columns)
        return (f"SELECT {cols} FROM {self._table(table)} WITH (UPDLOCK, HOLDLOCK)"
                + (f" WHERE {where_sql}" if where_sql else ""))

    def primary_key(self, table: str) -> list[str]:
        sch, _, tab = table.partition(".")
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(
                "SELECT k.COLUMN_NAME FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS c "
                "JOIN INFORMATION_SCHEMA.KEY_COLUMN_USAGE k ON k.CONSTRAINT_NAME = c.CONSTRAINT_NAME "
                "AND k.TABLE_SCHEMA = c.TABLE_SCHEMA AND k.TABLE_NAME = c.TABLE_NAME "
                "WHERE c.CONSTRAINT_TYPE = 'PRIMARY KEY' AND UPPER(c.TABLE_SCHEMA) = ? AND UPPER(c.TABLE_NAME) = ? "
                "ORDER BY k.ORDINAL_POSITION", sch.upper(), tab.upper())
            return [r[0] for r in cur.fetchall()]
        finally:
            conn.close()

    def _is_timeout(self, text: str) -> bool:
        return "HYT00" in text or "timeout" in text.lower()

    def _plain(self, value):
        import decimal

        return float(value) if isinstance(value, decimal.Decimal) else value

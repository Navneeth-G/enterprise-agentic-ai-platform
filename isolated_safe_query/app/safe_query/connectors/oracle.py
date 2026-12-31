"""Oracle connector, with python-oracledb in thin mode (no Oracle client to install).

Background and stop (build notes section 8): each query runs on its own clean connection
in a worker thread, which cancels its own query (connection.cancel). The time limit is
the driver's call timeout. Nothing else changes for Oracle: the same guardrails, the same
flow and the same templates, written for Oracle in templates/oracle.yaml.
"""
from __future__ import annotations

import threading
import uuid

import oracledb

from .. import secret_store
from .base import Connector, Estimate, LoginTooPowerful, QueryFailed, RunningQuery

BATCH_SIZE = 1000

# What each level may hold, as Oracle names it. DEBUG on code shows the code in ALL_SOURCE
# without the right to run it (templates: get_definition).
LEVEL_RIGHTS = {
    "read": {"system": {"CREATE SESSION"}, "objects": {"SELECT", "READ", "DEBUG"}},
    "change_rows": {"system": {"CREATE SESSION"}, "objects": {"SELECT", "READ", "DEBUG", "INSERT", "UPDATE",
                                                              "DELETE"}},
    "change_structure": {"system": {"CREATE SESSION"},
                         "objects": {"SELECT", "READ", "DEBUG", "INSERT", "UPDATE", "DELETE", "ALTER",
                                     "REFERENCES", "INDEX"}},
}


class OracleConnector(Connector):
    kind = "oracle"
    dialect = "oracle"
    # Extra harmless Oracle functions that SQLGlot reads as plain names.
    allowed_functions = frozenset({"TRUNC", "NVL2", "INSTR", "LPAD", "RPAD", "MONTHS_BETWEEN", "ADD_MONTHS",
                                   "LAST_DAY", "TO_NUMBER", "DECODE", "INITCAP"})

    @property
    def schemas(self) -> list[str]:
        return [s.upper() for s in self.settings.get("schemas", [self.default_schema])]

    def _connect(self, level: str = "read", timeout_s: float = 0, check: bool = True) -> oracledb.Connection:
        if check:
            self._check_login(level)  # before first use (architecture section 26)
        login = self.settings["logins"][level]
        try:
            conn = oracledb.connect(
                user=login["user"],
                password=secret_store.fetch(login["secret"]),  # fetched when connecting, kept only in memory
                dsn=f"{self.settings['host']}:{self.settings.get('port', 1521)}/{self.database}",
                tcp_connect_timeout=15)
        except secret_store.SecretUnavailable as exc:
            raise QueryFailed("SOURCE_UNAVAILABLE", str(exc)) from None
        except oracledb.Error as exc:
            raise QueryFailed("SOURCE_UNAVAILABLE", str(exc)) from None
        conn.autocommit = False
        if timeout_s:
            conn.call_timeout = int(max(1, timeout_s) * 1000)
        return conn

    # --- prove the login can do no more than its role -------------------------
    def login_rights(self, level: str = "read") -> dict:
        conn = self._connect(level, check=False)  # reading its own rights is the check itself
        try:
            cur = conn.cursor()
            system = {r[0] for r in cur.execute("SELECT privilege FROM session_privs")}
            roles = {r[0] for r in cur.execute("SELECT role FROM session_roles")}
            objects = {r[0] for r in cur.execute(
                "SELECT DISTINCT privilege FROM all_tab_privs WHERE grantee = USER")}
            return {"system": system, "roles": roles, "objects": objects}
        finally:
            conn.close()

    def verify_login(self, level: str = "read") -> None:
        rights = self.login_rights(level)
        allowed = LEVEL_RIGHTS[level]
        extra = (rights["system"] - allowed["system"]) | (rights["objects"] - allowed["objects"])
        extra |= {f"role {r}" for r in rights["roles"]}
        if extra:
            raise LoginTooPowerful(
                f"login for {self.source_name}/{level} can do more than its role: {', '.join(sorted(extra))}")

    # --- structure ------------------------------------------------------------
    def schema(self) -> dict[str, dict[str, dict[str, str]]]:
        conn = self._connect()
        try:
            cur = conn.cursor()
            binds = {f"s{i}": s for i, s in enumerate(self.schemas)}
            cur.execute(
                "SELECT owner, table_name, column_name, data_type FROM all_tab_columns "
                f"WHERE owner IN ({', '.join(':' + k for k in binds)}) ORDER BY owner, table_name, column_id", binds)
            out: dict[str, dict[str, dict[str, str]]] = {}
            for sch, table, column, dtype in cur:
                out.setdefault(sch, {}).setdefault(table, {})[column] = dtype.upper()
            return out
        finally:
            conn.close()

    # --- estimate without running ---------------------------------------------
    def estimate(self, sql: str) -> Estimate:
        statement = "sq" + uuid.uuid4().hex[:20]
        conn = self._connect()
        try:
            cur = conn.cursor()
            # PLAN_TABLE is the session's own temporary table: nothing in the database changes.
            cur.execute(f"EXPLAIN PLAN SET STATEMENT_ID = '{statement}' FOR {sql}")
            row = cur.execute("SELECT cost, cardinality FROM plan_table WHERE statement_id = :s AND id = 0",
                              {"s": statement}).fetchone()
            conn.rollback()
        except oracledb.Error as exc:
            raise QueryFailed("DATABASE_ERROR", str(exc)) from None
        finally:
            conn.close()
        cost, rows = (row or (0, 0))
        return Estimate(cost=float(cost or 0), rows=float(rows or 0))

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
            job._cancel_hook = conn.cancel
            job.state = "running"
            if job._stop_requested:
                raise QueryFailed(job._stop_kind, "stopped before it started")
            cur = conn.cursor()
            cur.arraysize = BATCH_SIZE
            cur.execute(job.sql)
            job.columns = [d[0] for d in cur.description] if cur.description else []
            rows: list[tuple] = []
            while cur.description and len(rows) <= job.row_limit:
                batch = cur.fetchmany(min(BATCH_SIZE, job.row_limit + 1 - len(rows)))
                if not batch:
                    break
                rows.extend(tuple(_plain(v) for v in r) for r in batch)
            job.more_rows = len(rows) > job.row_limit
            job.rows = rows[: job.row_limit]
            conn.rollback()  # a read leaves nothing behind
            job._finish("finished")
        except QueryFailed as exc:
            job.failure = exc
            job._finish("stopped" if exc.kind in ("STOPPED", "TIME_LIMIT") else "failed")
        except oracledb.Error as exc:
            text = str(exc)
            if job._stop_requested or "ORA-01013" in text:
                job.failure = QueryFailed(job._stop_kind if job._stop_requested else "STOPPED", text)
                job._finish("stopped")
            elif "DPY-4024" in text or "DPY-4011" in text and time_limit_s:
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


    # --- part 2 (the sample gives Safe Query no change login, so its switches stay greyed out) ---
    db_errors = (oracledb.Error,)
    param_style = ":n"

    def locking_select(self, table: str, columns: list[str], where_sql: str | None) -> str:
        cols = ", ".join(self.quote(c) for c in columns)
        return f"SELECT {cols} FROM {table} " + (f"WHERE {where_sql} " if where_sql else "") + "FOR UPDATE"

    def primary_key(self, table: str) -> list[str]:
        sch, _, tab = table.partition(".")
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute("SELECT cc.column_name FROM all_constraints k JOIN all_cons_columns cc "
                        "ON cc.owner = k.owner AND cc.constraint_name = k.constraint_name "
                        "WHERE k.constraint_type = 'P' AND k.owner = :1 AND k.table_name = :2 ORDER BY cc.position",
                        [sch.upper(), tab.upper()])
            return [r[0] for r in cur.fetchall()]
        finally:
            conn.close()

    def _canceller(self, conn, cur):
        return conn.cancel

    def _is_timeout(self, text: str) -> bool:
        return "DPY-4024" in text

    def _plain(self, value):
        return _plain(value)


def _plain(value):
    if isinstance(value, oracledb.LOB):
        return value.read()
    return value


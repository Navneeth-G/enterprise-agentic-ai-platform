"""What every connector must be able to do (architecture section 26).

A connector is a fixed rule talking to one kind of database. It is the only part
that changes between sources. No agent ever calls a connector or sees its rows:
only fixed rules do (steps 5 and 6).
"""
from __future__ import annotations

import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class Estimate:
    cost: float
    rows: float


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[tuple]
    more_rows: bool = False  # the database had more rows than the row limit


class QueryFailed(Exception):
    """The database could not run the query.

    raw_message may contain real values (section 18), so it is used only by fixed
    rules and is masked before it goes anywhere else.
    """

    def __init__(self, kind: str, raw_message: str):
        self.kind = kind  # DATABASE_ERROR, TIME_LIMIT, STOPPED, SOURCE_UNAVAILABLE
        self.raw_message = raw_message
        super().__init__(kind)


class LoginTooPowerful(QueryFailed):
    """The login can do more than its role, so the connector refuses to use it (architecture section 26)."""

    def __init__(self, detail: str):
        super().__init__("LOGIN_TOO_POWERFUL", detail)
        self.args = (detail,)


def failure_code(exc: QueryFailed, default: str = "SOURCE_UNAVAILABLE") -> str:
    """The reason code for a connection that failed: a login that can do too much says so."""
    return "LOGIN_TOO_POWERFUL" if isinstance(exc, LoginTooPowerful) else default


# A proven login is checked again after this long, in case someone gave it more rights (my call).
LOGIN_RECHECK_S = 3600


@dataclass
class RunningQuery:
    """A query running in the background on its own clean connection."""

    sql: str
    row_limit: int
    state: str = "waiting"  # waiting, running, finished, failed, stopped
    columns: list[str] = field(default_factory=list)
    rows: list[tuple] = field(default_factory=list)
    more_rows: bool = False
    failure: QueryFailed | None = None
    started_at: float = field(default_factory=time.time)
    ended_at: float | None = None
    database_query_id: str | None = None
    _done: threading.Event = field(default_factory=threading.Event, repr=False)
    _cancel_hook: object = field(default=None, repr=False)
    _stop_requested: bool = field(default=False, repr=False)
    _stop_kind: str = field(default="STOPPED", repr=False)  # STOPPED, or TIME_LIMIT when the Query Monitor stops it
    changed_rows: int | None = None   # part 2: how many rows a change touched
    backup_id: str | None = None

    def is_running(self) -> bool:
        return not self._done.is_set()

    def wait(self, timeout: float | None = None) -> bool:
        """True when the query has ended (finished, failed or stopped)."""
        return self._done.wait(timeout)

    def stop(self, kind: str = "STOPPED") -> None:
        """Stops the query in the database, not just on the screen (section 22)."""
        if not self._stop_requested:
            self._stop_kind = kind
        self._stop_requested = True
        hook = self._cancel_hook
        if hook is not None:
            try:
                hook()
            except Exception:
                pass

    def result(self) -> QueryResult:
        self.wait()
        if self.failure:
            raise self.failure
        return QueryResult(self.columns, self.rows, self.more_rows)

    def _finish(self, state: str) -> None:
        self.state = state
        self.ended_at = time.time()
        self._done.set()


class Connector(ABC):
    kind: str = ""
    dialect: str = ""  # SQLGlot dialect name
    # Guardrail 4: functions known to be harmless on this kind of source.
    allowed_functions: frozenset[str] = frozenset()

    def __init__(self, source_name: str, settings: dict):
        self.source_name = source_name
        self.settings = settings
        self._login_checked: dict[str, float] = {}  # level: when it was last proven
        self._login_lock = threading.Lock()

    def _check_login(self, level: str) -> None:
        """Before first use, prove the login can do no more than its role. If it can, nothing runs."""
        if time.time() - self._login_checked.get(level, 0) < LOGIN_RECHECK_S:
            return
        with self._login_lock:
            if time.time() - self._login_checked.get(level, 0) < LOGIN_RECHECK_S:
                return
            self.verify_login(level)  # raises LoginTooPowerful
            self._login_checked[level] = time.time()

    @property
    def database(self) -> str:
        return self.settings["database"]

    @property
    def default_schema(self) -> str:
        return self.settings.get("default_schema", "")

    @abstractmethod
    def verify_login(self, level: str = "read") -> None:
        """Prove the login can do no more than its role. Raises LoginTooPowerful."""

    @abstractmethod
    def schema(self) -> dict[str, dict[str, dict[str, str]]]:
        """{schema: {table: {column: type}}} for tables and views this login can see."""

    @abstractmethod
    def estimate(self, sql: str) -> Estimate:
        """The database's own estimate, without running the query (guardrail 10)."""

    @abstractmethod
    def start(self, sql: str, row_limit: int, time_limit_s: float, level: str = "read") -> RunningQuery:
        """Start a query in the background with a row limit and a time limit."""

    def run(self, sql: str, row_limit: int, time_limit_s: float) -> QueryResult:
        return self.start(sql, row_limit, time_limit_s).result()

    # --- part 2: a change, all in one piece (architecture section 21) -------------------------
    db_errors: tuple = ()
    param_style = "?"  # how the driver marks a value in a statement

    def param(self, i: int) -> str:
        return "?" if self.param_style == "?" else f":{i + 1}"

    def quote(self, name: str) -> str:
        return f'"{name}"'

    def locking_select(self, table: str, columns: list[str], where_sql: str | None) -> str:
        """The rows a change will touch, read and locked inside the change itself."""
        raise NotImplementedError

    def primary_key(self, table: str) -> list[str]:
        raise NotImplementedError

    def _canceller(self, conn, cur):
        return cur.cancel

    def _is_timeout(self, text: str) -> bool:
        return "timeout" in text.lower()

    def _plain(self, value):
        return value

    def start_change(self, plan: "ChangePlan", time_limit_s: float) -> RunningQuery:
        job = RunningQuery(sql=plan.statements[0][0], row_limit=0)
        threading.Thread(target=self._change_worker, args=(job, plan, time_limit_s), daemon=True).start()
        return job

    def _change_worker(self, job: RunningQuery, plan: "ChangePlan", time_limit_s: float) -> None:
        conn = None
        try:
            conn = self._connect(plan.level, timeout_s=time_limit_s)  # a clean connection, no autocommit
            cur = conn.cursor()
            job._cancel_hook = self._canceller(conn, cur)
            job.state = "running"
            if job._stop_requested:
                raise QueryFailed(job._stop_kind, "stopped before it started")
            if plan.backup_sql:  # the rows as they are now, locked until the change ends
                cur.execute(plan.backup_sql)
                job.columns = [d[0] for d in cur.description]
                job.rows = [tuple(self._plain(v) for v in r) for r in cur.fetchall()]
            if plan.store_backup is not None:
                try:
                    job.backup_id = plan.store_backup(job.columns, job.rows)
                except Exception as exc:  # no backup, no change
                    raise QueryFailed("BACKUP_FAILED", repr(exc)) from None
            if job._stop_requested:
                raise QueryFailed(job._stop_kind, "stopped before the change")
            changed = 0
            for sql, params in plan.statements:
                if params is None:
                    cur.execute(sql)
                else:
                    cur.execute(sql, params)
                changed += max(cur.rowcount, 0)
            job.changed_rows = changed
            if changed != plan.expected_rows:  # the check: exactly what the preview said, or nothing
                raise QueryFailed("CHANGE_MISMATCH", f"{changed} rows changed; the preview said {plan.expected_rows}")
            if job._stop_requested:
                raise QueryFailed(job._stop_kind, "stopped before it was saved")
            conn.commit()
            job._finish("finished")
        except QueryFailed as exc:
            _rollback(conn)
            job.failure = exc
            job._finish("stopped" if exc.kind in ("STOPPED", "TIME_LIMIT") else "failed")
        except Exception as exc:
            _rollback(conn)
            text = str(exc)
            if job._stop_requested:
                job.failure = QueryFailed(job._stop_kind, text)
                job._finish("stopped")
            elif self.db_errors and isinstance(exc, self.db_errors) and self._is_timeout(text):
                job.failure = QueryFailed("TIME_LIMIT", text)
                job._finish("stopped")
            else:
                job.failure = QueryFailed("DATABASE_ERROR", text)
                job._finish("failed")
        finally:
            job._cancel_hook = None
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass


def _rollback(conn) -> None:
    if conn is not None:
        try:
            conn.rollback()  # undone: as if the change never ran
        except Exception:
            pass


@dataclass
class ChangePlan:
    statements: list[tuple[str, list | None]]  # run in order, in one piece
    expected_rows: int
    backup_sql: str | None = None
    store_backup: object = None  # (columns, rows) -> backup id; raising means no change
    level: str = "change_rows"

"""Ready-made templates (architecture section 14).

Queries written once for each kind of source, run by fixed rules. No agent at all.
Templates still go through the sign-in, the guardrails, the limits, the records and
the stop check. They skip steps 2 and 4, because no agent writes the query.
"""
from __future__ import annotations

import functools
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .. import access, audit, config, connectors, labels, limits, pii, runner, secret_scan, stops, telemetry
from ..connectors.base import QueryFailed, failure_code
from ..guardrails import sql_guard
from ..reasons import Refused, describe

TEMPLATES = ("list_objects", "describe_table", "get_definition", "relationships", "column_profile")
NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_$#]{0,127}$")
FEW_VALUES = 20          # a safe column with this many distinct values or fewer shows its values (my call)
SAMPLE_ABOVE = 1_000_000  # profile works on a sample above this many rows (proposed)
SAMPLE_ROWS = 100_000
TYPES = {"table": "'U'", "view": "'V'", "procedure": "'P'", "function": "'FN', 'IF', 'TF'",
         "all": "'U', 'V', 'P', 'FN', 'IF', 'TF'"}


@dataclass
class TemplateOutcome:
    status: str
    job_id: str
    template: str
    columns: list[str] = field(default_factory=list)
    rows: list[dict] = field(default_factory=list)
    next_page: int | None = None
    hidden: list[str] = field(default_factory=list)     # what the definition scan hid
    notes: list[str] = field(default_factory=list)       # e.g. "worked on a sample of 100000 rows"
    masked_columns: list[str] = field(default_factory=list)
    tables_used: list[str] = field(default_factory=list)
    reason_code: str | None = None
    reason: str | None = None
    query: str | None = None
    checks: list = field(default_factory=list)


@functools.lru_cache(maxsize=None)
def sql_for(kind: str) -> dict:
    return yaml.safe_load((Path(__file__).parent / f"{kind}.yaml").read_text(encoding="utf-8"))


def _lit(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _object(name: str, default_schema: str) -> tuple[str, str]:
    """'dbo.TRADES' or 'TRADES' -> ('dbo', 'TRADES'), only if both parts are plain names."""
    sch, _, obj = name.rpartition(".")
    sch = sch or default_schema
    if not (NAME.match(sch) and NAME.match(obj)):
        raise Refused("UNKNOWN_TABLE", "That is not a valid object name.")
    return sch, obj


def _role_filter(allowed: set[str], schema_col: str, name_col: str, concat: str = "+") -> str:
    schemas = sorted({a.partition(".")[0] for a in allowed if a.endswith(".*")})
    names = sorted(a for a in allowed if not a.endswith(".*"))
    parts = []
    if schemas:
        parts.append(f"UPPER({schema_col}) IN ({', '.join(_lit(s) for s in schemas)})")
    if names:
        parts.append(f"UPPER({schema_col}) {concat} '.' {concat} UPPER({name_col}) IN ({', '.join(_lit(n) for n in names)})")
    return " OR ".join(parts) or "1 = 0"


class _Run:
    """One template request: its context, its records and its queries."""

    def __init__(self, agent: str, source: str, template: str, job_id: str):
        self.agent, self.source, self.template, self.job_id = agent, source, template, job_id
        self.conn = connectors.get(source)
        self.allowed = access.allowed_tables(agent, source)  # step 1's fixed rule
        self.sql = sql_for(self.conn.kind)
        self.concat = self.sql.get("concat", "+")   # how this kind of database joins text
        self.page_size = limits.get_int(agent, source, "structure_page")
        self.checks: list = []
        self.queries: list[str] = []

    def _ctx(self, internal: bool, limit: int) -> sql_guard.GuardContext:
        conn = self.conn
        common = dict(source=self.source, dialect=conn.dialect, database=conn.database,
                      source_functions=conn.allowed_functions, record_limit=limit, summary_limit=limit,
                      estimate=conn.estimate, max_cost=conn.settings.get("max_estimated_cost"))
        if internal:  # the column profile reads a real table, inside the agent's role
            return sql_guard.GuardContext(default_schema=conn.default_schema, schema=conn.schema(),
                                          allowed_tables=self.allowed, mask=False, **common)
        if not self.sql.get("estimate_catalog", True):
            # Oracle gives a read-only login no plan for its catalog views (ORA-01039). These queries
            # are fixed and reviewed; their page size and the time limit keep them light.
            common.update(estimate=None, no_estimate_reason="catalog query of a ready-made template: "
                                                            "limited by its page size and the time limit")
        return sql_guard.GuardContext(default_schema="sys", schema={}, mask=False, check_exists=False,
                                      allowed_tables=set(self.sql["catalog_views"]), **common)

    def query(self, sql: str, limit: int, internal: bool = False):
        stops.check(self.job_id)
        t3 = runner.now()
        guard = sql_guard.check(sql, self._ctx(internal, limit))
        audit.step(self.job_id, 3, "guardrails", "fixed rule", t3, "yes" if guard.ok else "no", guard.code,
                   detail={"template": self.template, "checks": [c.__dict__ for c in guard.checks]})
        self.checks = guard.checks
        if not guard.ok:
            raise Refused(guard.code or "CHECK_FAILED", guard.reason)
        self.queries.append(guard.safe_sql)
        stops.check(self.job_id)
        t5 = runner.now()
        with telemetry.step_span("safe_query.step5.execution", self.job_id, template=self.template):
            try:
                result = runner._watched(self.conn, guard.safe_sql, guard.row_limit, self.agent, self.source,
                                         self.job_id)
            except QueryFailed as exc:
                audit.step(self.job_id, 5, "execution", "fixed rule", t5, "no", exc.kind)
                raise Refused(exc.kind, describe(exc.kind)) from None
        audit.step(self.job_id, 5, "execution", "fixed rule", t5, "yes", None, detail={"rows": len(result.rows)})
        return result

    def obj(self, name: str) -> tuple[str, str]:
        sch, obj = _object(name, self.conn.default_schema)
        if self.sql.get("upper_names"):  # Oracle keeps plain names in capitals
            sch, obj = sch.upper(), obj.upper()
        return sch, obj

    def require_allowed(self, sch: str, obj: str) -> None:
        if not sql_guard.table_allowed(f"{sch}.{obj}".upper(), self.allowed):
            raise Refused("TABLE_NOT_ALLOWED", f"{describe('TABLE_NOT_ALLOWED')} Found {sch.upper()}.{obj.upper()}.")


def run(agent: str, source: str, template: str, params: dict | None = None, job_id: str | None = None,
        why: str | None = None) -> TemplateOutcome:
    params = params or {}
    job_id = job_id or runner.new_job_id()
    started = time.time()
    with telemetry.step_span("safe_query.template", job_id, agent=agent, source=source, template=template):
        out = TemplateOutcome("failed", job_id, template)
        try:
            audit.record(job_id, "received", agent=agent, responsible=access.responsible_person(agent),
                         request=audit.hide(f"template {template} {params}"), why=audit.hide(why),
                         source=source, template=template, status="received")
        except Exception:
            out.reason_code, out.reason = "AUDIT_UNAVAILABLE", describe("AUDIT_UNAVAILABLE")
            return out
        t1 = runner.now()
        try:
            if template not in TEMPLATES:
                raise Refused("UNKNOWN_TEMPLATE")
            from .. import switches

            needs = "can_read_definitions" if template == "get_definition" else (
                "can_read_data" if template == "column_profile" else None)
            if needs and not switches.on(agent, source, needs):
                raise Refused("SWITCHED_OFF", f"{describe('SWITCHED_OFF')} ({switches.ON_OFF[needs][0]})")
            r = _Run(agent, source, template, job_id)
            audit.step(job_id, 1, "context", "fixed rule", t1, "yes", "role allows this source")
            globals()[f"_{template}"](r, params, out)
            out.status = "answered"
            out.checks, out.query = r.checks, (r.queries[0] if r.queries else None)
        except stops.Stopped as s:
            out.status, out.reason_code, out.reason = "stopped", "STOPPED", s.reason
        except Refused as no:
            out.status = "failed" if no.code in ("DATABASE_ERROR", "SOURCE_UNAVAILABLE", "PII_CHECK_FAILED",
                                                 "SCAN_FAILED", "TIME_LIMIT", "LOGIN_TOO_POWERFUL") else "refused"
            if no.code in ("TIME_LIMIT", "STOPPED"):
                out.status = "stopped"
            out.reason_code, out.reason = no.code, no.detail
            out.rows = []
            if no.code in ("NOT_SIGNED_IN", "UNKNOWN_SOURCE", "SOURCE_NOT_ALLOWED"):
                audit.step(job_id, 1, "context", "fixed rule", t1, "no", no.code)
        except QueryFailed as exc:
            code = failure_code(exc)
            out.status, out.reason_code, out.reason = "failed", code, describe(code)
        dialect = connectors.get(source).dialect if source in config.sources() else "tsql"
        audit.record(job_id, "finished", agent=agent, source=source, template=template,
                     query=sql_guard.redact_sql(out.query, dialect) if out.query else None,
                     tables_used=out.tables_used, status=out.status, reason_code=out.reason_code,
                     checks=[c.__dict__ for c in out.checks] or None,
                     result_summary=audit.summary_of(len(out.rows), out.columns, out.masked_columns)
                     + (f"; hidden in definition: {', '.join(out.hidden)}" if out.hidden else ""),
                     rows_returned=len(out.rows), masked_columns=out.masked_columns,
                     duration_ms=int((time.time() - started) * 1000))
        return out


def _final_check(columns: list[str], rows: list[tuple]) -> list[dict]:
    t6 = runner.now()
    try:
        checked = pii.final_check(columns, rows)
    except pii.PiiCheckFailed:
        raise Refused("PII_CHECK_FAILED", describe("PII_CHECK_FAILED")) from None
    return [dict(zip(columns, r)) for r in checked.rows]


def _page(params: dict) -> int:
    try:
        page = int(params.get("page", 1))
    except (TypeError, ValueError):
        raise Refused("CHECK_FAILED", "page must be a whole number") from None
    if page < 1:
        raise Refused("CHECK_FAILED", "page must be 1 or more")
    return page


# --- the five templates ------------------------------------------------------------------
def _list_objects(r: _Run, params: dict, out: TemplateOutcome) -> None:
    page = _page(params)
    kind = str(params.get("object_type", "all")).lower()
    if kind not in TYPES:
        raise Refused("CHECK_FAILED", f"object_type must be one of {', '.join(TYPES)}")
    sql = r.sql["list_objects"].format(types=r.sql.get("types", TYPES)[kind], role_filter=_role_filter(r.allowed, "s.name", "o.name", r.concat),
                                       offset=(page - 1) * r.page_size, fetch=r.page_size + 1)
    res = r.query(sql, r.page_size)
    out.columns = res.columns
    out.rows = _final_check(res.columns, res.rows)
    out.next_page = page + 1 if res.more_rows else None


def _describe_table(r: _Run, params: dict, out: TemplateOutcome) -> None:
    sch, obj = r.obj(str(params.get("table", "")))
    r.require_allowed(sch, obj)
    cols = r.query(r.sql["describe_columns"].format(schema=_lit(sch), name=_lit(obj), fetch=r.page_size + 1),
                   r.page_size)
    if not cols.rows:
        raise Refused("UNKNOWN_TABLE", f"{describe('UNKNOWN_TABLE')} {sch}.{obj}")
    count = r.query(r.sql["row_count"].format(schema=_lit(sch), name=_lit(obj)), 1)
    out.columns = cols.columns
    out.rows = _final_check(cols.columns, cols.rows)
    label_of = labels.label_function(r.source)
    for row in out.rows:
        row["label"] = label_of(sch, obj, row["column_name"])
    out.columns.append("label")
    rows = count.rows[0][0] if count.rows else None
    out.notes.append(f"row count: {rows if rows is not None else 'unknown (not a table)'}")
    out.tables_used = [f"{sch}.{obj}".upper()]


def _get_definition(r: _Run, params: dict, out: TemplateOutcome) -> None:
    sch, obj = r.obj(str(params.get("object", params.get("table", ""))))
    r.require_allowed(sch, obj)
    kind = r.query(r.sql["object_type"].format(schema=_lit(sch), name=_lit(obj)), 1)
    if not kind.rows:
        raise Refused("UNKNOWN_TABLE", f"{describe('UNKNOWN_TABLE')} {sch}.{obj}")
    if str(kind.rows[0][0]).strip() == "U":
        text, object_type = _table_ddl(r, sch, obj), "USER_TABLE"
    else:
        by_line = r.sql.get("definition_by_line", False)  # Oracle keeps code one line per row
        res = r.query(r.sql["definition"].format(schema=_lit(sch), name=_lit(obj)), 5000 if by_line else 1)
        if not res.rows or res.rows[0][1] is None:
            raise Refused("CHECK_FAILED", "The database did not give a definition.")
        object_type = res.rows[0][0]
        text = "".join(str(row[1] or "") for row in res.rows) if by_line else res.rows[0][1]
    t6 = runner.now()
    try:
        scanned, hidden = secret_scan.scan(text)
    except secret_scan.ScanFailed:
        audit.step(r.job_id, 6, "definition scan", "fixed rule", t6, "no", "SCAN_FAILED")
        raise Refused("SCAN_FAILED", describe("SCAN_FAILED")) from None
    audit.step(r.job_id, 6, "definition scan", "fixed rule", t6, "yes",
               f"hidden: {', '.join(hidden)}" if hidden else "nothing to hide")
    out.columns = ["object", "object_type", "definition"]
    out.rows = [{"object": f"{sch}.{obj}", "object_type": object_type, "definition": scanned}]
    out.hidden = hidden
    out.tables_used = [f"{sch}.{obj}".upper()]


def _table_ddl(r: _Run, sch: str, obj: str) -> str:
    cols = r.query(r.sql["describe_columns"].format(schema=_lit(sch), name=_lit(obj), fetch=r.page_size + 1),
                   r.page_size)
    lines, keys = [], []
    for name, dtype, length, precision, scale, nullable, is_pk, _ in cols.rows:
        dtype = str(dtype).lower()
        if dtype in ("varchar", "char", "varbinary", "binary", "varchar2", "nvarchar2", "raw"):
            dtype += f"({'MAX' if length == -1 else length})"
        elif dtype in ("nvarchar", "nchar"):
            dtype += f"({'MAX' if length == -1 else length // 2})"
        elif dtype in ("decimal", "numeric", "number") and precision is not None:
            dtype += f"({precision},{scale})"
        lines.append(f"    {name} {dtype.upper()} {'NULL' if nullable in (True, 1) else 'NOT NULL'}")
        if is_pk:
            keys.append(name)
    if keys:
        lines.append(f"    PRIMARY KEY ({', '.join(keys)})")
    rel = r.query(r.sql["relationships"].format(
        role_filter_from="1 = 1", role_filter_to=_role_filter(r.allowed, "rs.name", "ro.name", r.concat),
        table_filter=f"AND ps.name = {_lit(sch)} AND po.name = {_lit(obj)}", offset=0, fetch=r.page_size + 1),
        r.page_size)
    for _, _, _, col, rsch, rtab, rcol in rel.rows:
        lines.append(f"    FOREIGN KEY ({col}) REFERENCES {rsch}.{rtab} ({rcol})")
    return f"CREATE TABLE {sch}.{obj} (\n" + ",\n".join(lines) + "\n);"


def _relationships(r: _Run, params: dict, out: TemplateOutcome) -> None:
    page = _page(params)
    table_filter = ""
    if params.get("table"):
        sch, obj = r.obj(str(params["table"]))
        r.require_allowed(sch, obj)
        table_filter = (f"AND ((ps.name = {_lit(sch)} AND po.name = {_lit(obj)}) "
                        f"OR (rs.name = {_lit(sch)} AND ro.name = {_lit(obj)}))")
    res = r.query(r.sql["relationships"].format(
        role_filter_from=_role_filter(r.allowed, "ps.name", "po.name", r.concat),
        role_filter_to=_role_filter(r.allowed, "rs.name", "ro.name", r.concat), table_filter=table_filter,
        offset=(page - 1) * r.page_size, fetch=r.page_size + 1), r.page_size)
    out.columns = res.columns
    out.rows = _final_check(res.columns, res.rows)
    out.next_page = page + 1 if res.more_rows else None


# --- the column profile --------------------------------------------------------------------
_SHAPES = [
    ("look like emails", re.compile(r"^[\w.+-]+@[\w-]+(\.[\w-]+)+$")),
    ("look like phone numbers", re.compile(r"^\+?[\d][\d ()\-.]{6,18}\d$")),
    ("are dates", re.compile(r"^\d{4}-\d{2}-\d{2}([ T].*)?$")),
    ("are whole numbers", re.compile(r"^-?\d+$")),
    ("are decimal numbers", re.compile(r"^-?\d+\.\d+$")),
    ("look like names (capitalised words)", re.compile(r"^[A-Z][a-z]+( [A-Z][a-z'\-]+)+$")),
]


def _shape(value) -> str:
    text = str(value)
    for label, pattern in _SHAPES:
        if pattern.match(text):
            return label
    if re.fullmatch(r"[A-Z]+", text):
        return f"are {len(text)} capital letters"
    if re.fullmatch(r"[A-Z0-9]+", text):
        return f"are {len(text)} capital letters and digits"
    return "are other text"


def patterns(values: list) -> list[str]:
    if not values:
        return []
    shapes = Counter(_shape(v) for v in values)
    out = []
    for label, n in shapes.most_common(3):
        share = n * 100 // len(values)
        out.append(f"all {label}" if n == len(values) else f"{share}% {label}")
    return out


def _column_profile(r: _Run, params: dict, out: TemplateOutcome) -> None:
    sch, obj = r.obj(str(params.get("table", "")))
    column = str(params.get("column", ""))
    if not NAME.match(column):
        raise Refused("UNKNOWN_COLUMN", describe("UNKNOWN_COLUMN"))
    r.require_allowed(sch, obj)
    schema = r.conn.schema()
    table_cols = {c.upper(): c for c in schema.get(sch, {}).get(obj, {})} or \
        next(({c.upper(): c for c in cols} for s, tabs in schema.items() if s.upper() == sch.upper()
              for t, cols in tabs.items() if t.upper() == obj.upper()), {})
    if column.upper() not in table_cols:
        raise Refused("UNKNOWN_COLUMN", f"{describe('UNKNOWN_COLUMN')} {column}")
    column = table_cols[column.upper()]
    table = f"{sch}.{obj}"
    label = labels.label_function(r.source)(sch, obj, column)

    count = r.query(r.sql["row_count"].format(schema=_lit(sch), name=_lit(obj)), 1)
    total = count.rows[0][0] if count.rows and count.rows[0][0] is not None else 0
    sample_top = r.sql.get("sample", "TOP {n}").format(n=SAMPLE_ROWS) if total > SAMPLE_ABOVE else ""
    if sample_top:
        out.notes.append(f"worked on a sample of {SAMPLE_ROWS} of {total} rows")
    stats = r.query(r.sql["profile_stats"].format(sample_top=sample_top, column=column, table=table), 1, internal=True)
    total_rows, distinct, empty, shortest, longest, smallest, largest = stats.rows[0]
    sample = r.query(r.sql["profile_sample"].format(column=column, table=table), 1000, internal=True)

    # Fixed rules saw the values; only a summary may leave, unless the column is safe.
    profile = {"column": f"{table}.{column}", "label": label, "total_rows": total_rows,
               "distinct_values": distinct, "empty_values": empty, "shortest": shortest, "longest": longest,
               "patterns": patterns([row[0] for row in sample.rows])}
    if label == "safe":
        profile["smallest"], profile["largest"] = smallest, largest
        if distinct is not None and distinct <= FEW_VALUES:
            vals = r.query(r.sql["profile_values"].format(column=column, table=table), FEW_VALUES + 1, internal=True)
            profile["values"] = [{"value": v, "rows": n} for v, n in vals.rows]
        checked = _final_check(["smallest", "largest"], [(profile["smallest"], profile["largest"])])[0]
        profile.update(checked)
        if "values" in profile:
            profile["values"] = [dict(zip(("value", "rows"), (row["value"], row["rows"])))
                                 for row in _final_check(["value", "rows"], [(v["value"], v["rows"])
                                                                             for v in profile["values"]])]
    else:
        out.masked_columns = [column]
        out.notes.append(f"{column} is {label.replace('_', ' ')}: only a summary, never its values")
    out.columns = list(profile)
    out.rows = [profile]
    out.tables_used = [table.upper()]

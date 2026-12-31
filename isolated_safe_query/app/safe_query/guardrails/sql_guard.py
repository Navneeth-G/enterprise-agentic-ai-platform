"""The guardrail checks (architecture section 16), with SQLGlot.

All fixed rules, every time. If any check fails or can't be completed, the answer
is no. What runs in the database is the SQL generated from the checked tree, so
what was checked is exactly what runs.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

import sqlglot
from sqlglot import exp
from sqlglot.errors import OptimizeError, SqlglotError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import traverse_scope

from ..connectors.base import Estimate, QueryFailed, failure_code
from ..reasons import describe

# Guardrail 4: functions known to be harmless, by SQLGlot's own names.
# Anything else, including user-defined functions and OPENROWSET/OPENQUERY, is refused.
SAFE_FUNCTIONS = frozenset({
    "Count", "Sum", "Min", "Max", "Avg", "Stddev", "StddevSamp", "StddevPop", "Variance", "VariancePop",
    "Cast", "TryCast", "Convert", "Coalesce", "Nullif", "If", "Case",
    "Upper", "Lower", "Length", "Substring", "Trim", "Left", "Right", "Concat", "ConcatWs",
    "StrPosition", "Replace", "Reverse", "Repeat", "Pad",
    "Round", "Abs", "Floor", "Ceil", "Sign", "Mod", "Pow", "Sqrt", "Ln", "Log", "Exp",
    "Year", "Month", "Day", "Quarter", "Week", "DayOfWeek", "DayOfMonth", "DayOfYear", "Hour", "Minute", "Second",
    "DateAdd", "DateDiff", "DateSub", "DateTrunc", "TimestampTrunc", "TimestampAdd", "TimestampDiff",
    "DateFromParts", "TsOrDsToDate", "TsOrDsAdd", "TsOrDsDiff", "StrToDate", "StrToTime", "TimeToStr",
    "Extract", "LastDay", "CurrentDate", "CurrentTimestamp", "CurrentDatetime", "Date", "ToChar", "ToDate",
    "RowNumber", "Rank", "DenseRank", "Ntile", "Lag", "Lead", "FirstValue", "LastValue", "PercentRank", "CumeDist",
    "GroupConcat", "ArrayAgg", "Greatest", "Least", "Nvl2", "Decode", "DecodeCase", "Coalesce",
    "And", "Or", "Xor", "Collate",  # operators that SQLGlot also counts as functions
    "DateStrToDate", "StrToDate", "TsOrDsToDate", "TimeStrToTime", "ToChar", "ToNumber",  # reading dates and numbers
    "Anonymous",  # plain names: checked against the source's own list below
})

# Statements and parts that change something, or reach outside the query.
_FORBIDDEN = tuple(getattr(exp, n) for n in (
    "Insert", "Update", "Delete", "Merge", "Create", "Drop", "Alter", "TruncateTable", "Command",
    "Execute", "Into", "Use", "Set", "Transaction", "Commit", "Rollback", "Grant", "Revoke", "Copy",
    "LoadData", "Lock", "NextValueFor", "Kill", "Cache", "Uncache", "Refresh", "Pragma", "Declare",
    "Analyze",
) if hasattr(exp, n))
_READ_ROOTS = (exp.Select, exp.Union, exp.Intersect, exp.Except)

_DATE_LIKE = re.compile(r"^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2}(\.\d+)?)?)?$")


@dataclass
class CheckOutcome:
    number: int
    name: str
    passed: bool
    detail: str = ""


@dataclass
class GuardContext:
    source: str
    dialect: str
    database: str
    default_schema: str
    schema: dict  # {schema: {table: {column: type}}}
    allowed_tables: set[str]  # "SCHEMA.TABLE", upper case
    source_functions: frozenset[str] = frozenset()
    level: str = "read"
    # (schema, table, column) -> "private" | "safe" | "not_sure". Missing means not sure.
    label_of: Callable[[str, str, str], str] | None = None
    record_limit: int = 5
    summary_limit: int = 100
    estimate: Callable[[str], Estimate] | None = None
    max_cost: float | None = None
    mask: bool = True  # False only for fixed-rule internal queries (column profile)
    # False only for ready-made templates on the database's own catalog views, which were
    # written once and tested against the sample database (architecture section 14).
    check_exists: bool = True
    no_estimate_reason: str | None = None  # why there is no database estimate, when a fixed rule allows that


@dataclass
class GuardResult:
    ok: bool
    code: str | None = None
    reason: str | None = None
    checks: list[CheckOutcome] = field(default_factory=list)
    safe_sql: str | None = None
    count_sql: str | None = None
    tables: list[str] = field(default_factory=list)
    masked_columns: list[str] = field(default_factory=list)
    kind: str = "records"
    row_limit: int = 0
    estimate: Estimate | None = None
    database_error: str | None = None  # raw, for fixed rules only: mask before showing anyone


class _No(Exception):
    def __init__(self, number: int, name: str, code: str, detail: str):
        self.number, self.name, self.code, self.detail = number, name, code, detail


def _key(*parts: str) -> str:
    return ".".join(p.upper() for p in parts if p)


def check(sql: str, ctx: GuardContext) -> GuardResult:
    result = GuardResult(ok=False)
    passed = result.checks

    def ok(number: int, name: str, detail: str = "") -> None:
        passed.append(CheckOutcome(number, name, True, detail))

    try:
        tree = _check_parse(sql, ctx)
        ok(1, "readable")
        tree = _check_one_command(tree)
        ok(2, "one command")
        _check_read_only(tree, ctx)
        ok(3, "does only what the role allows", "read only")
        _check_functions(tree, ctx)
        ok(4, "allowed functions")
        cte_names = {c.alias_or_name.upper() for c in tree.find_all(exp.CTE)}
        tables = _check_tables(tree, ctx, cte_names)
        result.tables = sorted(tables)
        ok(5, "allowed tables", ", ".join(result.tables))
        if ctx.check_exists:
            qualified = _check_exists(tree, ctx)
            ok(6, "tables and columns exist")
        else:
            qualified = None
            ok(6, "tables and columns exist", "ready-made template on catalog views")
        _check_no_star(tree)
        ok(7, "no select *")
        if ctx.mask and qualified is not None:
            result.masked_columns = _mask(tree, qualified, ctx)
            ok(8, "private columns masked", ", ".join(result.masked_columns) or "none needed")
        else:
            ok(8, "private columns masked", "internal query of a fixed rule; its output rule hides values")
        result.kind, result.row_limit, result.safe_sql, result.count_sql = _row_limit(tree, ctx)
        ok(9, "row limit", f"{result.kind}: at most {result.row_limit} rows")
        if ctx.estimate is not None:
            result.estimate = _check_heaviness(result.safe_sql, ctx)
            ok(10, "not needlessly heavy", f"estimated cost {result.estimate.cost:.2f}")
        elif ctx.no_estimate_reason:
            ok(10, "not needlessly heavy", ctx.no_estimate_reason)
        result.ok = True
        return result
    except _No as no:
        passed.append(CheckOutcome(no.number, no.name, False, no.detail))
        result.code, result.reason = no.code, no.detail
        if no.code == "DATABASE_ERROR":
            result.database_error = no.detail
            result.reason = "The database could not plan the query."
        result.safe_sql = None
        return result
    except Exception as exc:  # a check that can't be completed means no
        passed.append(CheckOutcome(len(passed) + 1, "check could not be completed", False, type(exc).__name__))
        result.code, result.reason, result.safe_sql = "CHECK_FAILED", describe("CHECK_FAILED"), None
        return result


# --- 1. readable ----------------------------------------------------------------
def _check_parse(sql: str, ctx: GuardContext) -> list:
    try:
        statements = sqlglot.parse(sql, read=ctx.dialect)
    except SqlglotError as exc:
        raise _No(1, "readable", "PARSE_FAILED", f"{describe('PARSE_FAILED')} {str(exc).splitlines()[0][:200]}")
    statements = [s for s in statements if s is not None and not isinstance(s, exp.Semicolon)]
    for s in statements:
        if any(isinstance(n, exp.Command) for n in s.walk()):
            raise _No(1, "readable", "PARSE_FAILED", describe("PARSE_FAILED"))
    if not statements:
        raise _No(1, "readable", "PARSE_FAILED", "There is no query.")
    return statements


# --- 2. exactly one command -------------------------------------------------------
def _check_one_command(statements: list) -> exp.Expression:
    if len(statements) != 1:
        raise _No(2, "one command", "MULTIPLE_COMMANDS", f"{describe('MULTIPLE_COMMANDS')} Found {len(statements)}.")
    return statements[0]


# --- 3. does only what the role allows ---------------------------------------------
def _check_read_only(tree: exp.Expression, ctx: GuardContext) -> None:
    if ctx.level != "read":
        raise _No(3, "does only what the role allows", "NOT_READ_ONLY", "Only reading is built so far.")
    if not isinstance(tree, _READ_ROOTS):
        raise _No(3, "does only what the role allows", "NOT_READ_ONLY",
                  f"{describe('NOT_READ_ONLY')} Found a {type(tree).__name__.upper()} command.")
    for node in tree.walk():
        if isinstance(node, _FORBIDDEN):
            raise _No(3, "does only what the role allows", "NOT_READ_ONLY",
                      f"{describe('NOT_READ_ONLY')} Found {type(node).__name__.upper()} inside the query.")
        if isinstance(node, exp.Table) and node.args.get("hints"):
            raise _No(3, "does only what the role allows", "NOT_READ_ONLY", "Table hints are not allowed.")
        if isinstance(node, exp.Select) and node.args.get("locks"):
            raise _No(3, "does only what the role allows", "NOT_READ_ONLY", "Locking reads are not allowed.")


# --- 4. allowed functions ---------------------------------------------------------
def function_name(node: exp.Func) -> str:
    return node.name.upper() if isinstance(node, exp.Anonymous) else type(node).__name__


def _check_functions(tree: exp.Expression, ctx: GuardContext) -> None:
    for node in tree.find_all(exp.Func):
        kind = type(node).__name__
        if kind not in SAFE_FUNCTIONS:
            raise _No(4, "allowed functions", "FUNCTION_NOT_ALLOWED",
                      f"{describe('FUNCTION_NOT_ALLOWED')} Found {node.sql_name()}.")
        if isinstance(node, exp.Anonymous):
            name = node.name.upper()
            dotted = isinstance(node.parent, exp.Dot)
            if dotted or name not in ctx.source_functions:
                raise _No(4, "allowed functions", "FUNCTION_NOT_ALLOWED",
                          f"{describe('FUNCTION_NOT_ALLOWED')} Found {name}.")


# --- 5. allowed tables --------------------------------------------------------------
def table_allowed(name: str, allowed: set[str]) -> bool:
    """name is SCHEMA.TABLE in upper case. 'SCHEMA.*' in the role allows every object in that schema."""
    return name in allowed or f"{name.partition('.')[0]}.*" in allowed


def _check_tables(tree: exp.Expression, ctx: GuardContext, cte_names: set[str]) -> set[str]:
    found: set[str] = set()
    for table in tree.find_all(exp.Table):
        if not isinstance(table.this, exp.Identifier) or not table.name:
            raise _No(5, "allowed tables", "TABLE_NOT_ALLOWED", "Only named tables may be read.")
        if len(table.parts) > 3:
            raise _No(5, "allowed tables", "TABLE_NOT_ALLOWED", "Other servers can't be reached.")
        if table.catalog and table.catalog.upper() != ctx.database.upper():
            raise _No(5, "allowed tables", "TABLE_NOT_ALLOWED", "Other databases can't be reached.")
        if not table.db and table.name.upper() in cte_names:
            continue
        name = _key(table.db or ctx.default_schema, table.name)
        if not table_allowed(name, ctx.allowed_tables):
            raise _No(5, "allowed tables", "TABLE_NOT_ALLOWED", f"{describe('TABLE_NOT_ALLOWED')} Found {name}.")
        found.add(name)
    if not found:
        raise _No(5, "allowed tables", "TABLE_NOT_ALLOWED", "The query reads no table.")
    return found


# --- 6. every table and column exists -----------------------------------------------
def _schema_upper(ctx: GuardContext) -> dict:
    return {s.upper(): {t.upper(): {c.upper(): ty for c, ty in cols.items()} for t, cols in tabs.items()}
            for s, tabs in ctx.schema.items()}


def _check_exists(tree: exp.Expression, ctx: GuardContext) -> exp.Expression:
    schema = _schema_upper(ctx)
    for name in {_key(t.db or ctx.default_schema, t.name) for t in tree.find_all(exp.Table)}:
        sch, _, tab = name.partition(".")
        if tab and tab not in schema.get(sch, {}) and table_allowed(name, ctx.allowed_tables):
            raise _No(6, "tables and columns exist", "UNKNOWN_TABLE", f"{describe('UNKNOWN_TABLE')} {name}.")
    try:
        return qualify(tree.copy(), schema=ctx.schema, dialect=ctx.dialect, db=ctx.default_schema,
                       validate_qualify_columns=True, expand_stars=False, quote_identifiers=False)
    except OptimizeError as exc:
        raise _No(6, "tables and columns exist", "UNKNOWN_COLUMN", f"{describe('UNKNOWN_COLUMN')} {str(exc)[:200]}")


# --- 7. no select * -------------------------------------------------------------------
def _check_no_star(tree: exp.Expression) -> None:
    for star in tree.find_all(exp.Star):
        if isinstance(star.parent, exp.Count):
            continue
        raise _No(7, "no select *", "SELECT_STAR", describe("SELECT_STAR"))


# --- 8. private and "not sure" columns masked ----------------------------------------
def _branches(node: exp.Expression) -> list[exp.Select]:
    if isinstance(node, (exp.Union, exp.Intersect, exp.Except)):
        return _branches(node.this) + _branches(node.expression)
    if isinstance(node, exp.Subquery):
        return _branches(node.this)
    return [node]


def _mask(tree: exp.Expression, qualified: exp.Expression, ctx: GuardContext) -> list[str]:
    label_of = ctx.label_of or (lambda s, t, c: "not_sure")
    scopes = list(traverse_scope(qualified))
    owner: dict[int, object] = {}
    for scope in scopes:
        for col in scope.columns:
            owner[id(col)] = scope

    def leaks(node: exp.Expression, counted: bool, seen: frozenset) -> bool:
        """True if a private or "not sure" value can reach the output through node."""
        for col in node.find_all(exp.Column):
            inside_count = counted or _inside_count(col, node)
            if inside_count:
                continue
            scope = owner.get(id(col))
            if scope is None:
                return True  # can't tell where it comes from: treat as private
            source = scope.sources.get(col.table)
            if isinstance(source, exp.Table):
                if label_of(source.db or ctx.default_schema, source.name, col.name) != "safe":
                    return True
            elif source is not None and hasattr(source, "expression"):
                key = (id(source), col.name)
                if key in seen:
                    continue
                inner = [p for b in _branches(source.expression) for p in b.expressions
                         if p.alias_or_name.upper() == col.name.upper()]
                if not inner:
                    return True
                if any(leaks(p, False, seen | {key}) for p in inner):
                    return True
            else:
                return True
        return False

    q_branches = _branches(qualified)
    o_branches = _branches(tree)
    width = len(o_branches[0].expressions)
    masked_positions = set()
    for qb in q_branches:
        for i, projection in enumerate(qb.expressions):
            if leaks(projection, False, frozenset()):
                masked_positions.add(i)
    masked = []
    for i in sorted(masked_positions):
        if i >= width:
            continue
        name = o_branches[0].expressions[i].alias_or_name or q_branches[0].expressions[i].alias_or_name
        masked.append(name)
        for ob in o_branches:
            original = ob.expressions[i]
            alias = original.alias_or_name or name
            hidden: exp.Expression = exp.Literal.string("***")
            if original.find(exp.AggFunc):
                # Keep it an aggregate, so the answer keeps one row per group: MIN('***').
                hidden = exp.Min(this=hidden)
            original.replace(exp.alias_(hidden, alias, quoted=False))
    return masked


def _inside_count(col: exp.Expression, stop: exp.Expression) -> bool:
    node = col.parent
    while node is not None and node is not stop.parent:
        if isinstance(node, exp.Count):
            return True
        node = node.parent
    return False


# --- 9. row limit -----------------------------------------------------------------------
def _is_summary(select: exp.Expression) -> bool:
    if not isinstance(select, exp.Select):
        return False
    if select.args.get("group") or select.args.get("distinct"):
        return True
    return any(p.find(exp.AggFunc) for p in select.expressions)


def _row_limit(tree: exp.Expression, ctx: GuardContext) -> tuple[str, int, str, str]:
    branches = _branches(tree)
    kind = "summary" if all(_is_summary(b) for b in branches) else "records"
    limit = ctx.summary_limit if kind == "summary" else ctx.record_limit

    requested = None
    node = tree.args.get("limit")
    if isinstance(node, exp.Limit):
        opts = node.args.get("limit_options")
        if opts is not None and (opts.args.get("percent") or opts.args.get("with_ties")):
            raise _No(9, "row limit", "LIMIT_NOT_SUPPORTED", describe("LIMIT_NOT_SUPPORTED"))
        if not isinstance(node.expression, exp.Literal) or node.expression.is_string:
            raise _No(9, "row limit", "LIMIT_NOT_SUPPORTED", describe("LIMIT_NOT_SUPPORTED"))
        requested = int(node.expression.this)
    elif isinstance(node, exp.Fetch):
        opts = node.args.get("limit_options")
        if opts is not None and (opts.args.get("percent") or opts.args.get("with_ties")):
            raise _No(9, "row limit", "LIMIT_NOT_SUPPORTED", describe("LIMIT_NOT_SUPPORTED"))
        count = node.args.get("count")
        if not isinstance(count, exp.Literal) or count.is_string:
            raise _No(9, "row limit", "LIMIT_NOT_SUPPORTED", describe("LIMIT_NOT_SUPPORTED"))
        requested = int(count.this)
    elif node is not None:
        raise _No(9, "row limit", "LIMIT_NOT_SUPPORTED", describe("LIMIT_NOT_SUPPORTED"))

    gen = dict(dialect=ctx.dialect, comments=False)
    # How many rows it would have been, for TOO_BIG. Same checked query, counted.
    inner = tree.copy()
    if requested is None and isinstance(inner, exp.Select):
        inner.set("order", None)
    count_sql = exp.select(exp.Count(this=exp.Star()).as_("n")).from_(inner.subquery("q")).sql(**gen)

    # The database stops after one row more than the limit, so we know if there were more.
    run = tree
    if requested is None or requested > limit:
        if isinstance(node, exp.Fetch):
            node.set("count", exp.Literal.number(limit + 1))
        elif isinstance(tree, exp.Select):
            tree.set("limit", None)
            run = tree.limit(limit + 1)
        else:
            run = tree.limit(limit + 1)
    return kind, limit, run.sql(**gen), count_sql


# --- 10. not needlessly heavy ------------------------------------------------------------
def _check_heaviness(sql: str, ctx: GuardContext) -> Estimate:
    try:
        estimate = ctx.estimate(sql)
    except QueryFailed as exc:
        raise _No(10, "not needlessly heavy", failure_code(exc, "DATABASE_ERROR"), exc.raw_message)
    if ctx.max_cost is not None and estimate.cost > ctx.max_cost:
        raise _No(10, "not needlessly heavy", "TOO_HEAVY",
                  f"{describe('TOO_HEAVY')} Estimated cost {estimate.cost:.0f}, allowed {ctx.max_cost:.0f}.")
    return estimate


# --- records -------------------------------------------------------------------------------
def redact_sql(sql: str, dialect: str) -> str:
    """The query as it may appear in records (audit log, traces, dashboard, mails).

    Text values inside it, such as a name in a filter, are hidden. Dates are kept.
    """
    try:
        trees = [t for t in sqlglot.parse(sql, read=dialect) if t is not None]
    except SqlglotError:
        return "<query could not be read; not recorded>"

    def hide(node):
        if isinstance(node, exp.Literal) and node.is_string and node.this != "***" and not _DATE_LIKE.match(node.this):
            return exp.Literal.string("?")
        return node

    return "; ".join(t.transform(hide).sql(dialect=dialect, comments=False) for t in trees)

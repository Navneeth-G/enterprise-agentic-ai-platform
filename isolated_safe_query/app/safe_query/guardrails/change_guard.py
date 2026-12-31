"""The guardrail checks for a change (architecture sections 16 and 21, part 2).

The same numbered checks as for a read, where they apply, plus check 11. A change is one
INSERT, UPDATE or DELETE on one table inside the role, for which the manager switched the
kind of change on, and which the database login allows (the first lock).

Fixed rules then build the queries that the change flow needs, from the checked change:
- the preview count ("this will change 12 rows"), checked by the read guardrails too,
- the example rows for the approvers (masked like any read),
- the copy of the rows for the backup, taken inside the change itself.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from ..reasons import describe
from . import sql_guard
from .sql_guard import CheckOutcome, GuardContext, _No

KINDS = {exp.Insert: "insert", exp.Update: "update", exp.Delete: "delete"}
EXAMPLE_ROWS = 5


@dataclass
class ChangeCheck:
    ok: bool
    code: str | None = None
    reason: str | None = None
    checks: list[CheckOutcome] = field(default_factory=list)
    kind: str | None = None
    table: str | None = None              # SCHEMA.TABLE, upper case
    sql: str | None = None                # the change, exactly as it will run
    query_hash: str | None = None         # approvals belong to this exact query
    columns: list[str] = field(default_factory=list)       # every column of the table
    set_columns: list[str] = field(default_factory=list)   # the columns the change writes
    where_sql: str | None = None
    count_sql: str | None = None          # read query: how many rows it will touch
    total_sql: str | None = None          # update, delete: how many rows the table has
    examples_sql: str | None = None       # read query: example rows for the approvers
    insert_rows: list[list] | None = None  # INSERT ... VALUES: the new rows, as written
    insert_select_sql: str | None = None   # INSERT ... SELECT: the rows it will add


def is_change(sql: str, dialect: str) -> bool:
    try:
        trees = [t for t in sqlglot.parse(sql, read=dialect) if t is not None]
    except SqlglotError:
        return False
    return len(trees) == 1 and type(trees[0]) in KINDS


def query_hash(sql: str) -> str:
    return hashlib.sha256(sql.strip().encode()).hexdigest()[:16]


def check(sql: str, ctx: GuardContext, allowed_kinds: set[str]) -> ChangeCheck:
    out = ChangeCheck(ok=False)

    def ok(number: int, name: str, detail: str = "") -> None:
        out.checks.append(CheckOutcome(number, name, True, detail))

    try:
        tree = sql_guard._check_one_command(sql_guard._check_parse(sql, ctx))
        ok(1, "readable")
        ok(2, "one command")
        kind = KINDS.get(type(tree))
        if kind is None:
            raise _No(3, "does only what the role allows", "NOT_READ_ONLY",
                      f"Only one INSERT, UPDATE or DELETE can change data. Found {type(tree).__name__.upper()}.")
        if kind not in allowed_kinds:
            raise _No(3, "does only what the role allows", "NOT_READ_ONLY",
                      f"This agent may not {kind} rows here: {describe('SWITCHED_OFF')}")
        _check_shape(tree, kind)
        out.kind = kind
        ok(3, "does only what the role allows", kind)
        sql_guard._check_functions(tree, ctx)
        ok(4, "allowed functions")
        target = _target(tree, ctx)
        tables = sql_guard._check_tables(tree, ctx, set())
        out.table = target
        ok(5, "allowed tables", ", ".join(sorted(tables)))
        columns = _columns_of(target, ctx)
        out.columns = columns
        out.set_columns = _set_columns(tree, kind, columns)
        ok(6, "tables and columns exist")
        ok(7, "no select *", "a change names its columns")
        ok(8, "private columns masked", "the approvers' example rows are masked like any read")
        ok(9, "row limit", "the change size limit applies after the preview")

        table_sql = exp.to_table(target, dialect=ctx.dialect)
        where = tree.args.get("where")
        if kind in ("update", "delete"):
            if where is None:  # check 11: say exactly which rows
                raise _No(11, "says which rows it touches", "NO_CONDITION",
                          "An update or delete must say exactly which rows it touches (a WHERE condition).")
            out.where_sql = where.this.sql(dialect=ctx.dialect)
            count = exp.select(exp.alias_(exp.Count(this=exp.Star()), "rows_touched")).from_(table_sql.copy())
            count = count.where(where.this.copy())
            examples = exp.select(*[exp.column(c) for c in columns]).from_(table_sql.copy()).where(where.this.copy())
            out.count_sql = count.sql(dialect=ctx.dialect)
            total = exp.select(exp.alias_(exp.Count(this=exp.Star()), "rows_total")).from_(table_sql.copy())
            out.total_sql = total.sql(dialect=ctx.dialect)
            out.examples_sql = examples.limit(EXAMPLE_ROWS).sql(dialect=ctx.dialect)
            # every expression the change uses must itself pass the read checks, on this table
            values = [e.args["expression"] for e in tree.expressions] if kind == "update" else []
            probe = exp.select(*[exp.alias_(v.copy(), f"v{i}") for i, v in enumerate(values)] or
                               [exp.alias_(exp.Count(this=exp.Star()), "n")]).from_(table_sql.copy())
            _read_checks(probe.where(where.this.copy()).sql(dialect=ctx.dialect), ctx)
        else:
            source = tree.expression
            if isinstance(source, exp.Values):
                rows = []
                for tup in source.expressions:
                    vals = list(tup.expressions) if isinstance(tup, exp.Tuple) else [tup]
                    if len(vals) != len(out.set_columns):
                        raise _No(6, "tables and columns exist", "UNKNOWN_COLUMN",
                                  "Each new row must give a value for every listed column.")
                    rows.append([_plain_value(v) for v in vals])
                out.insert_rows = rows
                out.count_sql = None
            else:
                select = source if isinstance(source, exp.Select) else None
                if select is None:
                    raise _No(3, "does only what the role allows", "NOT_READ_ONLY",
                              "New rows come from VALUES or from one SELECT.")
                out.insert_select_sql = select.sql(dialect=ctx.dialect)
                _read_checks(f"SELECT COUNT(*) AS n FROM ({out.insert_select_sql}) AS q", ctx)
                out.count_sql = f"SELECT COUNT(*) AS rows_touched FROM ({out.insert_select_sql}) AS q"
        ok(11, "says which rows it touches", out.where_sql or "new rows")
        if out.count_sql and ctx.estimate is not None:
            sql_guard._check_heaviness(out.count_sql, ctx)
        ok(10, "not needlessly heavy")
        out.sql = tree.sql(dialect=ctx.dialect)
        out.query_hash = query_hash(out.sql)
        out.ok = True
    except _No as no:
        out.checks.append(CheckOutcome(no.number, no.name, False, no.detail))
        out.code, out.reason = no.code, no.detail
    except Exception as exc:  # a check that can't be completed means no
        out.code, out.reason = "CHECK_FAILED", f"{describe('CHECK_FAILED')} ({type(exc).__name__})"
    return out


def _check_shape(tree: exp.Expression, kind: str) -> None:
    for node in tree.walk():
        if isinstance(node, (exp.Into, exp.Merge, exp.Create, exp.Drop, exp.Alter, exp.Command, exp.Returning)):
            raise _No(3, "does only what the role allows", "NOT_READ_ONLY", "Only the change itself is allowed.")
        if isinstance(node, exp.Table) and node.args.get("hints"):
            raise _No(3, "does only what the role allows", "NOT_READ_ONLY", "Table hints are not allowed.")
        if node is not tree and isinstance(node, (exp.Insert, exp.Update, exp.Delete)):
            raise _No(2, "one command", "MULTIPLE_COMMANDS", "A change can't hold another change.")
    shapes = ("returning", "limit", "order", "joins", "from_", "using", "with_", "tables", "options", "hint",
              "conflict", "overwrite", "alternative", "ignore", "partition", "source", "settings", "is_function")
    for arg in shapes + (("where",) if kind == "insert" else ()):
        if tree.args.get(arg):
            raise _No(3, "does only what the role allows", "NOT_READ_ONLY",
                      f"This form of {kind.upper()} is not allowed ({arg}): change one table, with its own condition.")
    if kind == "insert" and not isinstance(tree.this, exp.Schema):
        raise _No(6, "tables and columns exist", "UNKNOWN_COLUMN", "An insert must list its columns.")


def _target(tree: exp.Expression, ctx: GuardContext) -> str:
    table = tree.this.this if isinstance(tree.this, exp.Schema) else tree.this
    if not isinstance(table, exp.Table):
        raise _No(5, "allowed tables", "TABLE_NOT_ALLOWED", "A change must name its table.")
    name = sql_guard._key(table.db or ctx.default_schema, table.name)
    schema = sql_guard._schema_upper(ctx)
    sch, _, tab = name.partition(".")
    if tab not in schema.get(sch, {}):
        raise _No(6, "tables and columns exist", "UNKNOWN_TABLE", f"{describe('UNKNOWN_TABLE')} {name}.")
    return name


def _columns_of(target: str, ctx: GuardContext) -> list[str]:
    sch, _, tab = target.partition(".")
    for s, tables in ctx.schema.items():
        if s.upper() == sch:
            for t, cols in tables.items():
                if t.upper() == tab:
                    return list(cols)
    return []


def _set_columns(tree: exp.Expression, kind: str, columns: list[str]) -> list[str]:
    known = {c.upper(): c for c in columns}
    if kind == "update":
        names = [e.this.name for e in tree.expressions]
    elif kind == "insert":
        names = [c.name for c in tree.this.expressions]
    else:
        return []
    out = []
    for n in names:
        if n.upper() not in known:
            raise _No(6, "tables and columns exist", "UNKNOWN_COLUMN", f"{describe('UNKNOWN_COLUMN')} {n}.")
        out.append(known[n.upper()])
    for col in tree.find_all(exp.Column):
        if not col.table and col.name.upper() not in known and kind != "insert":
            raise _No(6, "tables and columns exist", "UNKNOWN_COLUMN", f"{describe('UNKNOWN_COLUMN')} {col.name}.")
    return out


def _plain_value(node: exp.Expression):
    if isinstance(node, exp.Null):
        return None
    if isinstance(node, exp.Literal):
        return node.this if node.is_string else (int(node.this) if node.this.lstrip("-").isdigit()
                                                 else float(node.this))
    if isinstance(node, exp.Neg) and isinstance(node.this, exp.Literal):
        return -_plain_value(node.this)
    raise _No(4, "allowed functions", "FUNCTION_NOT_ALLOWED", "New rows hold plain values only.")


def _read_checks(sql: str, ctx: GuardContext) -> None:
    """The expressions and conditions of a change must pass the read guardrails as well."""
    probe = GuardContext(**{**ctx.__dict__, "estimate": None, "mask": False})
    result = sql_guard.check(sql, probe)
    if not result.ok:
        failed = next((c for c in result.checks if not c.passed), None)
        raise _No(failed.number if failed else 3, failed.name if failed else "readable",
                  result.code or "CHECK_FAILED", result.reason or describe("CHECK_FAILED"))


def redact_change(sql: str, dialect: str, label_of, default_schema: str, table: str) -> str:
    """The change as people may see it (approvers, mails, records).

    Values are shown where they go into, or are compared with, a safe column; every
    other text value is hidden. (Section 34 asks how values in a change are hidden: my call.)
    """
    try:
        tree = sqlglot.parse_one(sql, read=dialect)
    except SqlglotError:
        return "<change could not be read; not shown>"
    sch, _, tab = table.partition(".")

    def safe(column: str) -> bool:
        return bool(label_of) and label_of(sch, tab, column) == "safe"

    keep: set[int] = set()
    for node in tree.walk():
        if isinstance(node, (exp.EQ, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE)):
            col, lit = (node.this, node.expression)
            if isinstance(lit, exp.Column):
                col, lit = lit, col
            if isinstance(col, exp.Column) and isinstance(lit, exp.Literal) and safe(col.name):
                keep.add(id(lit))
        if isinstance(node, exp.In) and isinstance(node.this, exp.Column) and safe(node.this.name):
            keep.update(id(v) for v in node.expressions if isinstance(v, exp.Literal))
    if isinstance(tree, exp.Update):
        for e in tree.expressions:
            if isinstance(e.expression, exp.Literal) and safe(e.this.name):
                keep.add(id(e.expression))
    if isinstance(tree, exp.Insert) and isinstance(tree.this, exp.Schema) and isinstance(tree.expression, exp.Values):
        names = [c.name for c in tree.this.expressions]
        for tup in tree.expression.expressions:
            for name, v in zip(names, tup.expressions if isinstance(tup, exp.Tuple) else [tup]):
                if isinstance(v, exp.Literal) and safe(name):
                    keep.add(id(v))

    def hide(node):
        # Text values are hidden unless they belong to a safe column; numbers are kept, as in every record.
        if isinstance(node, exp.Literal) and node.is_string and id(node) not in keep:
            return exp.Literal.string("?")
        return node

    return tree.transform(hide, copy=False).sql(dialect=dialect)

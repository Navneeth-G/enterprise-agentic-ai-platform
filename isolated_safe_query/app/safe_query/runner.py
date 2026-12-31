"""Runs one query through the fixed-rule steps, with records at every step.

Step 1's fixed rule (who may see what), step 3 (guardrails), step 5 (execution
with limits), step 6 (final PII check). In milestones 2 and 3 the queries are
typed by hand; the AI agents arrive in milestone 6 and reuse these steps.
"""
from __future__ import annotations

import datetime as dt
import time
import uuid
from dataclasses import dataclass, field

from . import access, audit, config, connectors, labels, limits, pii, stops, telemetry
from .connectors.base import QueryFailed, failure_code
from .guardrails import sql_guard
from .reasons import Refused, describe

PREVIEW_ROWS = 5


@dataclass
class Outcome:
    status: str  # answered, refused, failed, stopped
    job_id: str
    reason_code: str | None = None
    reason: str | None = None
    query: str | None = None
    columns: list[str] = field(default_factory=list)
    rows: list[list] = field(default_factory=list)
    tables_used: list[str] = field(default_factory=list)
    masked_columns: list[str] = field(default_factory=list)
    would_be_rows: int | None = None  # TOO_BIG: how many rows it would have been
    guard: sql_guard.GuardResult | None = None
    writer_feedback: str | None = None  # for the Query writer: the reason, with private values hidden


def new_job_id() -> str:
    return "q-" + uuid.uuid4().hex[:10]


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def guard_context(agent: str, source: str, catalog_labels: dict | None = None) -> sql_guard.GuardContext:
    from . import switches

    if source in config.sources() and not switches.on(agent, source, "can_read_data"):
        raise Refused("SWITCHED_OFF", f"{describe('SWITCHED_OFF')} (Can read data)")
    tables = access.allowed_tables(agent, source)  # step 1's fixed rule: only what this role may see
    conn = connectors.get(source)
    settings = config.source(source)
    return sql_guard.GuardContext(
        source=source,
        dialect=conn.dialect,
        database=conn.database,
        default_schema=conn.default_schema,
        schema=conn.schema(),
        allowed_tables=tables,
        source_functions=conn.allowed_functions,
        label_of=labels.label_function(source, catalog_labels),
        record_limit=limits.get_int(agent, source, "record_rows"),
        summary_limit=limits.get_int(agent, source, "summary_rows"),
        estimate=conn.estimate,
        max_cost=settings.get("max_estimated_cost"),
    )


def masked_error(raw: str) -> str:
    """A database error can contain a real value. Hide quoted text and anything private."""
    import re

    text = re.sub(r"'[^']*'", "'?'", raw or "")
    text = re.sub(r"\[[^\]]*\]\s*\[[^\]]*\]\s*(\[[^\]]*\])?", "", text).strip()
    try:
        return pii.mask_text(text)[0][:500]
    except pii.PiiCheckFailed:
        return "The database gave an error."


def run(agent: str, source: str, sql: str, job_id: str | None = None, request: str | None = None,
        why: str | None = None, try_number: int = 1, record_request: bool = True) -> Outcome:
    """Guardrails, execution and the final PII check for one query, recorded at every step."""
    job_id = job_id or new_job_id()
    started = time.time()
    with telemetry.step_span("safe_query.request", job_id, agent=agent, source=source):
        if record_request:
            try:
                audit.record(job_id, "received", agent=agent, responsible=access.responsible_person(agent),
                             request=audit.hide(request or "(query typed by hand)"), why=audit.hide(why),
                             source=source, status="received")
            except Exception:
                # Nothing runs without a record.
                return Outcome("failed", job_id, "AUDIT_UNAVAILABLE", describe("AUDIT_UNAVAILABLE"))
        out = _run_steps(agent, source, sql, job_id, try_number)
        if record_request:
            finish(out, agent, source, started)
        return out


def finish(out: Outcome, agent: str, source: str, started: float, template: str | None = None) -> None:
    dialect = connectors.get(source).dialect if source in config.sources() else "tsql"
    audit.record(
        out.job_id, "finished", agent=agent, source=source, template=template,
        query=sql_guard.redact_sql(out.query, dialect) if out.query else None,
        tables_used=out.tables_used, status=out.status, reason_code=out.reason_code,
        checks=[c.__dict__ for c in out.guard.checks] if out.guard else None,
        result_summary=audit.summary_of(len(out.rows), out.columns, out.masked_columns) if out.columns else None,
        rows_returned=len(out.rows), masked_columns=out.masked_columns,
        duration_ms=int((time.time() - started) * 1000))


def _run_steps(agent: str, source: str, sql: str, job_id: str, try_number: int) -> Outcome:
    try:
        return _steps(agent, source, sql, job_id, try_number)
    except stops.Stopped as s:
        return Outcome("stopped", job_id, "STOPPED", s.reason)


def _steps(agent: str, source: str, sql: str, job_id: str, try_number: int) -> Outcome:
    stops.check(job_id)
    t1 = now()
    try:
        ctx = guard_context(agent, source)
    except Refused as no:
        audit.step(job_id, 1, "context", "fixed rule", t1, "no", no.code)
        return Outcome("refused", job_id, no.code, no.detail)
    except QueryFailed as exc:
        code = failure_code(exc)
        audit.step(job_id, 1, "context", "fixed rule", t1, "no", code)
        return Outcome("failed", job_id, code, describe(code))
    audit.step(job_id, 1, "context", "fixed rule", t1, "yes", "role allows this source", try_number)

    # --- step 3: guardrails -----------------------------------------------------
    stops.check(job_id)
    t3 = now()
    with telemetry.step_span("safe_query.step3.guardrails", job_id) as span:
        guard = sql_guard.check(sql, ctx)
        span.set_attribute("safe_query.decision", "yes" if guard.ok else "no")
        span.set_attribute("safe_query.checks", "; ".join(
            f"{c.number}:{'pass' if c.passed else 'FAIL'}" for c in guard.checks))
        if guard.code:
            span.set_attribute("safe_query.reason_code", guard.code)
    audit.step(job_id, 3, "guardrails", "fixed rule", t3, "yes" if guard.ok else "no", guard.code, try_number,
               {"checks": [c.__dict__ for c in guard.checks], "masked": guard.masked_columns})
    if not guard.ok:
        feedback = masked_error(guard.database_error) if guard.database_error else guard.reason
        return Outcome("refused", job_id, guard.code, guard.reason, guard=guard, writer_feedback=feedback,
                       tables_used=guard.tables)
    return execute_checked(agent, source, guard, ctx, job_id, try_number)


def _watched(conn, sql: str, row_limit: int, agent: str, source: str, job_id: str):
    """Runs a query in the background; the Query Monitor stops it when it must (section 20)."""
    from . import monitor

    rq = conn.start(sql, row_limit, monitor.hard_time_limit(agent, source))
    monitor.watch(job_id, rq, agent, source)
    return rq.result()


def execute_checked(agent: str, source: str, guard: sql_guard.GuardResult, ctx, job_id: str,
                    try_number: int = 1) -> Outcome:
    """Step 5 (execution, within limits) and step 6 (final PII check) for a checked query."""
    stops.check(job_id)
    conn = connectors.get(source)
    t5 = now()
    with telemetry.step_span("safe_query.step5.execution", job_id,
                             query=sql_guard.redact_sql(guard.safe_sql, ctx.dialect)) as span:
        try:
            result = _watched(conn, guard.safe_sql, guard.row_limit, agent, source, job_id)
            would_be = None
            if result.more_rows:
                would_be = _watched(conn, guard.count_sql, 1, agent, source, job_id).rows[0][0]
        except QueryFailed as exc:
            span.set_attribute("safe_query.decision", exc.kind)
            audit.step(job_id, 5, "execution", "fixed rule", t5, "no", exc.kind, try_number)
            status = "stopped" if exc.kind in ("TIME_LIMIT", "STOPPED") else "failed"
            return Outcome(status, job_id, exc.kind, describe(exc.kind), guard.safe_sql, guard=guard,
                           tables_used=guard.tables, writer_feedback=masked_error(exc.raw_message))
        span.set_attribute("safe_query.rows", len(result.rows))
    audit.step(job_id, 5, "execution", "fixed rule", t5, "yes", None, try_number,
               {"rows": len(result.rows), "more_rows": result.more_rows})

    # --- step 6: final PII check ------------------------------------------------
    stops.check(job_id)
    t6 = now()
    rows = result.rows[:PREVIEW_ROWS] if would_be is not None else result.rows
    try:
        checked = pii.final_check(result.columns, rows)
    except pii.PiiCheckFailed:
        audit.step(job_id, 6, "final PII check", "fixed rule", t6, "no", "PII_CHECK_FAILED", try_number)
        return Outcome("failed", job_id, "PII_CHECK_FAILED", describe("PII_CHECK_FAILED"), guard.safe_sql,
                       guard=guard, tables_used=guard.tables)
    masked = sorted(set(guard.masked_columns) | set(checked.columns_touched))
    audit.step(job_id, 6, "final PII check", "fixed rule", t6, "yes",
               f"{checked.masked_cells} values hidden" if checked.masked_cells else "nothing more to hide", try_number,
               {"kinds": checked.kinds, "columns": checked.columns_touched})

    if would_be is not None:
        return Outcome("refused", job_id, "TOO_BIG",
                       f"{describe('TOO_BIG')} It would have been {would_be} rows; the limit is {guard.row_limit}.",
                       guard.safe_sql, result.columns, checked.rows, guard.tables, masked, would_be, guard)
    return Outcome("answered", job_id, None, None, guard.safe_sql, result.columns, checked.rows, guard.tables,
                   masked, None, guard)

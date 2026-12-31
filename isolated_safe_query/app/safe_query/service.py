"""The front door's actions: ask, check, get, stop and report (architecture section 10).

The same checks run behind MCP and the web API; only the way in differs.
"""
from __future__ import annotations

import concurrent.futures
import datetime as dt
import logging

from psycopg.types.json import Jsonb

from . import access, audit, contract, limits, monitor, runner, stops, store, templates
from .contract import AskRequest, GovernedResult
from .reasons import Refused, describe
from .signin import Identity

RESULT_KEPT_HOURS = 24  # my call (section 27)
log = logging.getLogger(__name__)


def _refusal(job_id: str, code: str, detail: str | None = None, status: str = "refused") -> GovernedResult:
    return GovernedResult(status=status, job_id=job_id, reason_code=code, reason=detail or describe(code))


def _record_refusal(identity: Identity, job_id: str, req: AskRequest | None, result: GovernedResult,
                    own_why: str | None = None) -> None:
    audit.record(job_id, "received", agent=identity.name, request=audit.hide(req.question if req else None),
                 why=own_why or audit.hide(req.why if req else None), template=req.template if req else None,
                 source=req.source if req else None, status="received")
    audit.record(job_id, "finished", agent=identity.name, status=result.status, reason_code=result.reason_code,
                 source=req.source if req else None, template=req.template if req else None)


def _fair_use(agent: str) -> None:
    """Each team has limits on a shared service, so one busy team can't slow everyone else down."""
    team = access.agent_info(agent)["team"]
    allowed = int(limits.get(agent, "*", "requests_per_hour"))
    row = store.one(
        "SELECT count(*) AS n FROM audit_log a JOIN access_rights r ON r.agent = a.agent "
        "WHERE r.team = %s AND a.event = 'received' AND a.created_at > now() - interval '1 hour'", (team,))
    if row["n"] >= allowed:
        raise Refused("FAIR_USE_LIMIT", f"{describe('FAIR_USE_LIMIT')} Limit: {allowed} requests per hour.")


def _pick_source(agent: str, req: AskRequest) -> str | None:
    if req.source:
        return req.source
    sources = access.allowed_sources(agent)
    return sources[0] if len(sources) == 1 else None


def save_job(result: GovernedResult, agent: str, source: str | None, query: str | None = None) -> None:
    expires = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=RESULT_KEPT_HOURS)
    stopped = stops.request_stopped(result.job_id) if result.status == "stopped" else None
    store.execute(
        "INSERT INTO query_jobs (job_id, agent, source, status, query, masked_result, result_expires_at, "
        "stopped_by, stop_reason) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (job_id) DO UPDATE SET "
        "status = EXCLUDED.status, query = COALESCE(EXCLUDED.query, query_jobs.query), "
        "masked_result = EXCLUDED.masked_result, result_expires_at = EXCLUDED.result_expires_at, "
        "stopped_by = COALESCE(EXCLUDED.stopped_by, query_jobs.stopped_by), "
        "stop_reason = COALESCE(EXCLUDED.stop_reason, query_jobs.stop_reason), updated_at = now()",
        (result.job_id, agent, source, result.status, _recorded_query(query, source), Jsonb(result.model_dump()),
         expires, stopped["who"] if stopped else None,
         (stopped["why"] if stopped else result.reason) if result.status == "stopped" else None))
    if result.status in ("failed", "stopped") and result.reason_code != "MODEL_UNAVAILABLE":
        # The Ops helper explains it for the dashboard. Without the AI model it can't; it can be asked later.
        from . import ops_helper

        ops_helper.explain_soon(result.job_id)


def _recorded_query(query: str | None, source: str | None) -> str | None:
    """Queries are recorded with their text values hidden (section 18)."""
    if not query:
        return None
    from . import connectors
    from .guardrails import sql_guard

    try:
        return sql_guard.redact_sql(query, connectors.get(source).dialect if source else "tsql")
    except Exception:
        return "<query could not be read; not recorded>"


def _start_record(job_id: str, agent: str, source: str | None, req: AskRequest, own_why: str | None) -> None:
    request = {"template": req.template, "values": req.values, "page": req.page,
               "want_summary": req.want_summary} if req.template else None
    store.execute(
        "INSERT INTO query_jobs (job_id, agent, source, status, why, request, worker, heartbeat_at) "
        "VALUES (%s,%s,%s,'running',%s,%s,%s,now())",
        (job_id, agent, source, own_why or audit.hide(req.why), Jsonb(request) if request else None, monitor.WORKER))


def ask(identity: Identity, req: AskRequest, job_id: str | None = None, read_only: bool = False,
        own_why: str | None = None) -> GovernedResult:
    """own_why: the reason to write down as it is, only for a request Safe Query makes itself. Fixed rules
    build it from a sign-in name and a job number, and the private-value check would hide some job numbers."""
    job_id = job_id or runner.new_job_id()
    if identity.kind != "agent":
        return _refusal(job_id, "NOT_SIGNED_IN", "Only agents ask through the front door; people use the dashboard.")
    try:
        access.agent_info(identity.name)
        _fair_use(identity.name)
    except Refused as no:
        result = _refusal(job_id, no.code, no.detail)
        _record_refusal(identity, job_id, req, result, own_why)
        return result
    everything = stops.everything_stopped()
    if everything:  # new requests get "stopped" with the reason, until someone presses Resume
        result = _refusal(job_id, "STOPPED", f"Everything was stopped by {everything['who']}: {everything['why']}",
                          status="stopped")
        _record_refusal(identity, job_id, req, result, own_why)
        return result

    source = _pick_source(identity.name, req)
    if req.template and not source:
        result = GovernedResult(status="need_more_info", job_id=job_id,
                                clarify="Which source? This agent may use: "
                                        + ", ".join(access.allowed_sources(identity.name)))
        _record_refusal(identity, job_id, req, result, own_why)
        return result

    # Every request is a background job (section 20). The asker waits at most quick_wait_s.
    _start_record(job_id, identity.name, source, req, own_why)
    job = monitor.start_job(job_id, lambda: _work(identity.name, req, source, job_id, read_only, own_why))
    wait = limits.get(identity.name, source or "*", "quick_wait_s")
    try:
        return job.result(timeout=wait)
    except concurrent.futures.TimeoutError:
        return GovernedResult(status="running", job_id=job_id,
                              reason=f"Still running after {wait:g} seconds. Use check and get with this job number.")


def _work(agent: str, req: AskRequest, source: str | None, job_id: str, read_only: bool = False,
          own_why: str | None = None) -> GovernedResult:
    try:
        result = (_template(agent, req, source, job_id) if req.template
                  else _question(agent, req, source, job_id, read_only, own_why))
    except Exception as exc:
        log.exception("request %s failed", job_id)
        from . import flow

        flow.record_error(job_id, exc)
        result = _refusal(job_id, "INTERNAL_ERROR", status="failed")
    save_job(result, agent, source, result.query)
    return result


def _template(agent: str, req: AskRequest, source: str, job_id: str) -> GovernedResult:
    values = dict(req.values)
    if req.page:
        values["page"] = req.page
    out = templates.run(agent, source, req.template, values, job_id=job_id, why=req.why)
    result = GovernedResult(
        status=out.status, job_id=job_id, rows=contract.rows_as_dicts(out.columns, out.rows), query=out.query,
        tables_used=out.tables_used, masked_columns=out.masked_columns, reason_code=out.reason_code,
        reason=out.reason, next_page=out.next_page, hidden=out.hidden, notes=out.notes)
    if req.want_summary and result.status == "answered":
        from . import flow

        result.summary = flow.summarize(job_id, f"{req.template} {values}", out.query, out.columns, result.rows)
    return result


def _question(agent: str, req: AskRequest, source: str | None, job_id: str, read_only: bool,
              own_why: str | None) -> GovernedResult:
    from . import flow  # the agents (milestone 6)

    return flow.ask(agent, req, source, job_id, read_only, own_why)


def continue_left_behind(job: dict) -> GovernedResult:
    """The Query Monitor picks up a job that a restart left behind (section 28)."""
    job_id, agent, source = job["job_id"], job["agent"], job["source"]
    try:
        if job["request"]:  # a template: quick and only reads, so it simply runs again once
            r = job["request"]
            req = AskRequest(template=r["template"], values=r.get("values") or {}, page=r.get("page"),
                             want_summary=r.get("want_summary", False), why=job.get("why") or "picked up",
                             source=source)
            result = _template(agent, req, source, job_id)
        else:  # a question: the flow goes on from its last saved step
            from . import flow

            result = flow.resume(job_id, agent, source)
    except Exception:
        log.exception("picking up %s failed", job_id)
        result = _refusal(job_id, "LEFT_BEHIND", status="failed")
    save_job(result, agent, source, result.query)
    return result


def end_left_behind(job: dict) -> None:
    result = _refusal(job["job_id"], "LEFT_BEHIND", status="failed")
    save_job(result, job["agent"], job["source"])
    audit.record(job["job_id"], "finished", agent=job["agent"], source=job["source"], status="failed",
                 reason_code="LEFT_BEHIND")


def _own_job(identity: Identity, job_id: str) -> dict:
    row = store.one("SELECT * FROM query_jobs WHERE job_id = %s", (job_id,))
    if not row or (identity.kind == "agent" and row["agent"] != identity.name):
        raise Refused("UNKNOWN_JOB")
    return row


def check(identity: Identity, job_id: str) -> GovernedResult:
    try:
        row = _own_job(identity, job_id)
    except Refused as no:
        return _refusal(job_id, no.code)
    return GovernedResult(status=row["status"], job_id=job_id,
                          reason_code=(row["masked_result"] or {}).get("reason_code"),
                          reason=(row["masked_result"] or {}).get("reason"))


def get(identity: Identity, job_id: str) -> GovernedResult:
    try:
        row = _own_job(identity, job_id)
    except Refused as no:
        return _refusal(job_id, no.code)
    if row["status"] == "running":
        return GovernedResult(status="running", job_id=job_id, reason=contract.STATUSES["running"])
    if row["masked_result"] is None or (row["result_expires_at"] and
                                        row["result_expires_at"] < dt.datetime.now(dt.timezone.utc)):
        return GovernedResult(status=row["status"], job_id=job_id, reason_code="RESULT_EXPIRED",
                              reason=describe("RESULT_EXPIRED"))
    return GovernedResult(**row["masked_result"])


def stop(identity: Identity, job_id: str, why: str) -> GovernedResult:
    try:
        row = _own_job(identity, job_id)
    except Refused as no:
        return _refusal(job_id, no.code)
    stops.stop("request", identity.name, why, job_id=job_id)
    monitor.stop_running(job_id)
    store.execute("UPDATE query_jobs SET stopped_by = %s, stop_reason = %s WHERE job_id = %s AND stopped_by IS NULL",
                  (identity.name, audit.hide(why), job_id))
    audit.record(job_id, "stop", agent=identity.name, status="stopped", why=audit.hide(why))
    if row["status"] == "waiting_for_approval":
        from . import changes

        changes.tick_soon()  # the waiting change ends at once, with nothing changed
    return GovernedResult(status="stopped" if row["status"] in ("running", "waiting_for_approval") else row["status"],
                          job_id=job_id, reason=f"Stop requested by {identity.name}.")


def report(identity: Identity, job_id: str, why: str) -> dict:
    from . import feedback

    try:
        _own_job(identity, job_id)
    except Refused as no:
        return {"status": "refused", "reason_code": no.code, "reason": describe(no.code)}
    return feedback.report(job_id, identity.name, why)


def report_status(identity: Identity, feedback_id: int) -> dict:
    """The asking agent is told when its report was confirmed or turned down, with the reason."""
    from . import feedback

    try:
        out = feedback.status(feedback_id)
    except Refused as no:
        return {"status": "refused", "reason_code": no.code, "reason": describe(no.code)}
    if identity.kind == "agent" and out["reporter"] != identity.name:
        return {"status": "refused", "reason_code": "UNKNOWN_REPORT", "reason": describe("UNKNOWN_REPORT")}
    return out

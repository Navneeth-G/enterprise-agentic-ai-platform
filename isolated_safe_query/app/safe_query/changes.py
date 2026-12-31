"""The change flow (architecture section 21, milestones 12 and 13). All fixed rules, except the people approving.

 preview -> approvals -> backup -> change -> check -> mail

- Preview: how many rows the change touches, and masked example rows, without changing anything.
  The Explainer describes it in plain words for the approvers.
- Approvals: named people on the agent's approvers list approve or reject on the dashboard.
  Nobody approves their own request; no agent ever approves. One reject stops it. Approvals
  belong to one exact query. Not enough approvals in time: it ends as expired.
  A change bigger than the size limit always needs at least one approval.
- Backup, change and check run in one piece inside the database: the rows are read and locked,
  copied to the backup space, changed, and counted. Any difference, failure or stop: everything
  is undone. No backup (when it is switched on): no change.
- Then one mail: done, how many rows, which backup, with an Undo link.

The request waits in the LangGraph flow (interrupt) while people decide, saved in Safe Query's
own database, so it survives a restart. A fixed rule (tick) resumes it when the decision is in.
"""
from __future__ import annotations

import datetime as dt
import logging
import threading

from psycopg.types.json import Jsonb

from . import access, agents, audit, backups, connectors, grounding, limits, mail, monitor, pii, runner, stops, store, switches
from .guardrails import change_guard, sql_guard
from .reasons import Refused, describe
from .signin import Identity

log = logging.getLogger(__name__)
TICK_S = 5


# --- preview -----------------------------------------------------------------------------------
def size_limit() -> int:
    return int(limits.ceilings().get("change_size_limit", 1000))


def preview(agent: str, source: str, cc: change_guard.ChangeCheck, ctx, job_id: str, request: str) -> dict:
    conn = connectors.get(source)
    if cc.insert_rows is not None:
        rows = len(cc.insert_rows)
    else:
        rows = int(runner._watched(conn, cc.count_sql, 1, agent, source, job_id).rows[0][0])
    # counted, not read from the condition: "WHERE 1 = 1" and every other way of saying "all" count the same
    every_row = bool(cc.total_sql) and rows > 0 and rows >= int(
        runner._watched(conn, cc.total_sql, 1, agent, source, job_id).rows[0][0])
    examples = _examples(agent, source, cc, ctx, job_id)
    needed = int(switches.number(agent, source, "approvals_needed")) if switches.on(agent, source, "ask_approval") else 0
    too_big = rows > size_limit()
    if too_big or every_row:
        needed = max(needed, 1)  # not a switch: a big change, or one to every row, always needs someone to look
    shown = change_guard.redact_change(cc.sql, ctx.dialect, ctx.label_of, ctx.default_schema, cc.table)
    backup_on = switches.on(agent, source, "take_backup")
    description = _describe(job_id, request, shown, cc, rows, backup_on)
    if every_row:
        description = f"This touches every row in the table. {description}"
    return {"rows": rows, "examples": examples, "approvals_needed": needed, "size_limit_hit": too_big,
            "query_shown": shown, "backup_on": backup_on, "description": description}


def _examples(agent: str, source: str, cc: change_guard.ChangeCheck, ctx, job_id: str) -> dict:
    """Masked like any read: private and not-sure values become ***."""
    if cc.insert_rows is not None:
        sch, _, tab = cc.table.partition(".")
        rows = [[v if ctx.label_of and ctx.label_of(sch, tab, c) == "safe" else "***"
                 for c, v in zip(cc.set_columns, r)] for r in cc.insert_rows[:change_guard.EXAMPLE_ROWS]]
        columns = cc.set_columns
    else:
        sql = cc.examples_sql if cc.examples_sql else f"{cc.insert_select_sql}"
        guard = sql_guard.check(sql, ctx)
        if not guard.ok:
            return {"columns": [], "rows": [], "note": "Example rows could not be shown."}
        result = runner._watched(connectors.get(source), guard.safe_sql, change_guard.EXAMPLE_ROWS, agent, source,
                                 job_id)
        columns, rows = result.columns, [list(r) for r in result.rows]
    checked = pii.final_check(columns, [tuple(r) for r in rows])
    return {"columns": columns, "rows": [[_json_safe(v) for v in r] for r in checked.rows]}


def _json_safe(v):
    return v if v is None or isinstance(v, (str, int, float, bool)) else str(v)


def _describe(job_id: str, request: str, shown: str, cc, rows: int, backup_on: bool) -> str:
    verb = {"insert": "add", "update": "change", "delete": "delete"}[cc.kind]
    fallback = f"This will {verb} {rows} row{'s' if rows != 1 else ''} in {cc.table}." + (
        "" if backup_on else " There is no backup: this can't be undone.")
    given = {"request": request, "change_with_text_values_hidden": shown, "kind": cc.kind, "table": cc.table,
             "rows_it_will_touch": rows, "backup": "yes" if backup_on else "no backup, this can't be undone"}
    try:
        out, _ = agents.ask("explainer", agents.Summary, job_id, change=given)
        text, _ = pii.mask_text(out.summary.strip()[:800])
        if grounding.made_up_figures(text, given):
            return fallback
        return text if backup_on or "undone" in text.lower() else f"{text} There is no backup: this can't be undone."
    except (agents.ModelUnavailable, agents.AgentAnswerUnusable, pii.PiiCheckFailed):
        return fallback


# --- the request and its approvals -------------------------------------------------------------
def record_request(job_id: str, agent: str, source: str, cc: change_guard.ChangeCheck, pv: dict, why: str) -> None:
    hours = switches.number(agent, source, "approval_hours")
    store.execute(
        "INSERT INTO change_requests (job_id, query_hash, agent, responsible, source, kind, table_name, query_shown, "
        "why, preview_rows, examples, description, approvals_needed, approvers_list, backup_on, size_limit_hit, "
        "expires_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
        (job_id, cc.query_hash, agent, access.responsible_person(agent), source, cc.kind, cc.table, pv["query_shown"],
         audit.hide(why), pv["rows"], Jsonb(pv["examples"]), pv["description"], pv["approvals_needed"],
         switches.text(agent, source, "approvers"), pv["backup_on"], pv["size_limit_hit"],
         dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=hours)))
    if not store.one("SELECT 1 AS x FROM change_events WHERE job_id = %s AND query_hash = %s AND event = 'requested'",
                     (job_id, cc.query_hash)):
        _event(job_id, cc.query_hash, "requested", agent, rows=pv["rows"])


def _event(job_id: str, query_hash: str | None, event: str, by: str | None, why: str | None = None,
           rows: int | None = None, backup_id: str | None = None) -> None:
    store.execute("INSERT INTO change_events (job_id, query_hash, event, by_whom, why, rows, backup_id) "
                  "VALUES (%s,%s,%s,%s,%s,%s,%s)", (job_id, query_hash, event, by, why, rows, backup_id))
    audit.record(job_id, f"change {event}", agent=by if by and "@" not in by else None,
                 responsible=by if by and "@" in by else None, status=event, rows_returned=rows,
                 why=audit.hide(why))


def request(job_id: str) -> dict | None:
    return store.one("SELECT * FROM change_requests WHERE job_id = %s ORDER BY created_at DESC LIMIT 1", (job_id,))


def events(job_id: str) -> list[dict]:
    return store.query("SELECT * FROM change_events WHERE job_id = %s ORDER BY event_id", (job_id,))


def mail_approvers(job_id: str) -> None:
    """Once per exact query. The mail holds only a link: mail systems open links to check them."""
    cr = request(job_id)
    if store.one("SELECT 1 AS x FROM change_events WHERE job_id = %s AND query_hash = %s AND event = 'approvers mailed'",
                 (job_id, cr["query_hash"])):
        return
    people = switches.approver_lists().get(cr["approvers_list"], [])
    text = (f"{access.display_name(cr['agent'])} asks to {cr['kind']} {cr['preview_rows']} rows in {cr['table_name']} ({cr['source']}).\n"
            f"Why: {cr['why'] or 'not given'}\n\n{cr['description']}\n\n"
            f"{cr['approvals_needed']} approval(s) are needed by {cr['expires_at']:%Y-%m-%d %H:%M} UTC.\n"
            + ("" if cr["backup_on"] else "NO BACKUP: this change can't be undone.\n")
            + f"\nLook at it and decide on the dashboard (sign in first):\n"
              f"{mail.dashboard_url('/approvals/' + job_id)}\n")
    for person in people:
        try:
            mail.send(person, f"Safe Query: a change waits for your approval ({job_id})", text)
        except mail.MailUnavailable:
            pass
    _event(job_id, cr["query_hash"], "approvers mailed", "fixed rule", ", ".join(people))


def _decided(job_id: str, query_hash: str) -> list[dict]:
    return store.query("SELECT * FROM change_events WHERE job_id = %s AND query_hash = %s "
                       "AND event IN ('approved', 'rejected') ORDER BY event_id", (job_id, query_hash))


def _may_decide(who: Identity, job_id: str, query_hash: str) -> dict:
    if who.kind != "person":
        raise Refused("NOT_ALLOWED", "No agent can ever approve a change.")
    cr = request(job_id)
    job = store.one("SELECT status FROM query_jobs WHERE job_id = %s", (job_id,))
    if not cr or not job or job["status"] != "waiting_for_approval":
        raise Refused("NOT_WAITING")
    if query_hash != cr["query_hash"]:
        raise Refused("QUERY_CHANGED")
    person = who.email or who.name
    if person not in switches.approver_lists().get(cr["approvers_list"], []) or not who.in_group(cr["approvers_list"]):
        raise Refused("NOT_AN_APPROVER")
    if person == cr["responsible"]:
        raise Refused("SELF_APPROVAL", f"{describe('SELF_APPROVAL')} You are responsible for {cr['agent']}.")
    if any(d["by_whom"] == person for d in _decided(job_id, query_hash)):
        raise Refused("ALREADY_APPROVED")
    return cr


def approve(who: Identity, job_id: str, query_hash: str) -> None:
    cr = _may_decide(who, job_id, query_hash)
    _event(job_id, cr["query_hash"], "approved", who.email or who.name)
    tick_soon()


def reject(who: Identity, job_id: str, query_hash: str, why: str) -> None:
    if not why or len(why.strip()) < 3:
        raise Refused("REASON_NEEDED")
    cr = _may_decide(who, job_id, query_hash)
    _event(job_id, cr["query_hash"], "rejected", who.email or who.name, why.strip())
    tick_soon()


def decision(job_id: str) -> str | None:
    """approved, rejected, expired, stopped, or None while it is still waiting."""
    cr = request(job_id)
    if not cr:
        return None
    if stops.everything_stopped() or stops.request_stopped(job_id):
        return "stopped"
    decided = _decided(job_id, cr["query_hash"])
    if any(d["event"] == "rejected" for d in decided):
        return "rejected"
    if sum(d["event"] == "approved" for d in decided) >= cr["approvals_needed"]:
        return "approved"
    if dt.datetime.now(dt.timezone.utc) >= cr["expires_at"]:
        return "expired"
    return None


def tick() -> list[str]:
    """Resumes every waiting change whose decision is in. Runs every few seconds inside Safe Query."""
    resumed = []
    for job in store.query("SELECT job_id, agent, source FROM query_jobs WHERE status = 'waiting_for_approval'"):
        d = decision(job["job_id"])
        if not d:
            continue
        claimed = store.one("UPDATE query_jobs SET status = 'running', worker = %s, heartbeat_at = now() "
                            "WHERE job_id = %s AND status = 'waiting_for_approval' RETURNING job_id",
                            (monitor.WORKER, job["job_id"]))
        if not claimed:
            continue  # another worker took it
        from . import flow, service

        def work(job=job, d=d):
            result = flow.resume_change(job["job_id"], job["agent"], job["source"], d)
            service.save_job(result, job["agent"], job["source"], result.query)
            return result

        monitor.start_job(job["job_id"], work)
        resumed.append(job["job_id"])
    for undo in store.query(
            "SELECT e.job_id, e.backup_id, e.by_whom, e.why FROM change_events e WHERE e.event = 'undo requested' "
            "AND NOT EXISTS (SELECT 1 FROM change_events d WHERE d.backup_id = e.backup_id "
            "AND d.event IN ('undone', 'undo failed'))"):
        _run_undo(undo)
    return resumed


_tick_lock = threading.Lock()
_runs_here = False  # True only in the Safe Query service, once its change rules have started


def tick_soon() -> None:
    """Looks at once instead of in a few seconds, but only inside the Safe Query service. The dashboard only
    records decisions: it must never run a change or an undo, because it has no way to reach the backups."""
    if not _runs_here:
        return  # the service sees the decision within TICK_S seconds

    def run():
        if _tick_lock.acquire(blocking=False):
            try:
                tick()
            except Exception:
                log.exception("the change rules could not look at waiting changes")
            finally:
                _tick_lock.release()
    threading.Thread(target=run, daemon=True).start()


def loop(stop_event: threading.Event) -> None:
    last_housekeeping = 0.0
    import time

    while not stop_event.wait(TICK_S):
        if _tick_lock.acquire(blocking=False):
            try:
                tick()
            except Exception:
                log.exception("the change rules could not look at waiting changes")
            finally:
                _tick_lock.release()
        if time.time() - last_housekeeping > 3600:  # backups: once an hour is enough for a daily rule
            try:
                backups.housekeeping()
            except Exception:
                log.exception("backup housekeeping failed")
            last_housekeeping = time.time()


def start_loop() -> threading.Event:
    global _runs_here
    _runs_here = True
    stop_event = threading.Event()
    threading.Thread(target=loop, args=(stop_event,), daemon=True, name="sq-change-rules").start()
    return stop_event


# --- backup, change and check, in one piece ------------------------------------------------------
def apply(agent: str, source: str, cc: dict, job_id: str) -> dict:
    """Returns {status, reason_code, reason, rows, backup_id}."""
    conn = connectors.get(source)
    cr = request(job_id)
    expected = cr["preview_rows"]
    keys = conn.primary_key(cc["table"])
    backup_on = cr["backup_on"]
    keep_days = switches.number(agent, source, "keep_backups_days")
    plan = connectors.base.ChangePlan(statements=[(cc["sql"], None)], expected_rows=expected)
    if backup_on:
        if not keys:
            return _ended(job_id, cr, "failed", "BACKUP_FAILED", "The table has no primary key, so a backup "
                                                                 "could not say which rows to put back.")
        if cc["kind"] in ("update", "delete"):
            plan.backup_sql = conn.locking_select(cc["table"], cc["columns"], cc["where_sql"])
            plan.store_backup = lambda cols, rows: backups.save(job_id, source, cc["table"], cc["kind"], cols, rows,
                                                                keys, keep_days)
        else:  # an insert: the backup says which rows were added
            if not set(k.upper() for k in keys) <= set(c.upper() for c in cc["set_columns"]):
                return _ended(job_id, cr, "failed", "BACKUP_FAILED", "The new rows must give their key, so a "
                                                                     "backup can say which rows were added.")
            if cc.get("insert_rows") is not None:
                at = [[c.upper() for c in cc["set_columns"]].index(k.upper()) for k in keys]
                key_rows = [tuple(r[i] for i in at) for r in cc["insert_rows"]]
                plan.store_backup = lambda cols, rows: backups.save(job_id, source, cc["table"], "insert", keys,
                                                                    key_rows, keys, keep_days)
            else:
                plan.backup_sql = f"SELECT {', '.join(conn.quote(k) for k in keys)} FROM ({cc['insert_select_sql']}) q"
                plan.store_backup = lambda cols, rows: backups.save(job_id, source, cc["table"], "insert", cols, rows,
                                                                    keys, keep_days)
    rq = conn.start_change(plan, monitor.hard_time_limit(agent, source))
    monitor.watch(job_id, rq, agent, source)
    if rq.state == "finished":
        _event(job_id, cr["query_hash"], "changed", "fixed rule", rows=rq.changed_rows, backup_id=rq.backup_id)
        _mail_everyone(job_id, cr, "done", f"Done: {rq.changed_rows} rows changed in {cr['table_name']}."
                       + (f" Backup {rq.backup_id}. Undo: {mail.dashboard_url('/backups/' + rq.backup_id)}"
                          if rq.backup_id else " There was no backup: this can't be undone."))
        return {"status": "answered", "reason_code": None, "rows": rq.changed_rows, "backup_id": rq.backup_id,
                "reason": f"{rq.changed_rows} rows changed." + (f" Backup {rq.backup_id}." if rq.backup_id
                                                                 else " No backup: this can't be undone.")}
    kind = rq.failure.kind if rq.failure else "DATABASE_ERROR"
    if kind == "CHANGE_MISMATCH":
        return _ended(job_id, cr, "failed", "CHANGE_MISMATCH",
                      f"{describe('CHANGE_MISMATCH')} {rq.changed_rows} rows, the preview said {expected}.")
    if kind in ("STOPPED", "TIME_LIMIT"):
        return _ended(job_id, cr, "stopped", kind, f"{describe(kind)} Everything was undone.")
    if kind == "BACKUP_FAILED":
        return _ended(job_id, cr, "failed", "BACKUP_FAILED")
    return _ended(job_id, cr, "failed", "DATABASE_ERROR",
                  f"The database refused the change, so nothing changed. {runner.masked_error(rq.failure.raw_message)}"
                  if rq.failure else None)


def _ended(job_id: str, cr: dict, status: str, code: str, reason: str | None = None) -> dict:
    event = {"CHANGE_MISMATCH": "mismatch", "STOPPED": "stopped", "TIME_LIMIT": "stopped",
             "BACKUP_FAILED": "backup failed", "REJECTED": "rejected", "EXPIRED": "expired"}.get(code, "failed")
    if event not in ("rejected",):  # a reject was recorded when it was pressed
        _event(job_id, cr["query_hash"], event, "fixed rule", reason)
    _mail_everyone(job_id, cr, event, reason or describe(code))
    return {"status": status, "reason_code": code, "reason": reason or describe(code), "rows": 0, "backup_id": None}


def end_without_change(job_id: str, decision_: str) -> dict:
    cr = request(job_id)
    if decision_ == "rejected":
        last = [d for d in _decided(job_id, cr["query_hash"]) if d["event"] == "rejected"][-1]
        return _ended(job_id, cr, "refused", "REJECTED", f"{describe('REJECTED')} {last['by_whom']}: {last['why']}")
    if decision_ == "expired":
        return _ended(job_id, cr, "expired", "EXPIRED", "Not enough people approved in time.")
    return _ended(job_id, cr, "stopped", "STOPPED", "The change was stopped while it waited. Nothing changed.")


def _mail_everyone(job_id: str, cr: dict, what: str, text: str) -> None:
    people = set(switches.approver_lists().get(cr["approvers_list"], []))
    if cr.get("responsible"):
        people.add(cr["responsible"])
    body = (f"{text}\n\nChange {job_id}: {cr['kind']} in {cr['table_name']} ({cr['source']}), asked by {access.display_name(cr['agent'])}.\n"
            + ("" if cr["backup_on"] else "No backup: this can't be undone.\n")
            + f"Details: {mail.dashboard_url('/jobs/' + job_id)}\n")
    for person in sorted(people):
        try:
            mail.send(person, f"Safe Query: change {what} ({job_id})", body)
        except mail.MailUnavailable:
            pass


# --- Undo, from a backup (milestone 14) --------------------------------------------------------------
def request_undo(who: Identity, backup_id: str, why: str) -> None:
    if who.kind != "person" or not who.in_group(*backups.CAN_KEEP_OR_UNDO):
        raise Refused("NOT_ALLOWED")
    if not why or len(why.strip()) < 3:
        raise Refused("REASON_NEEDED")
    b = backups.info(backup_id)
    if b["deleted"]:
        raise Refused("BACKUP_GONE")
    if b["used_for_undo"] or store.one("SELECT 1 AS x FROM change_events WHERE backup_id = %s AND event = "
                                       "'undo requested'", (backup_id,)):
        raise Refused("ALREADY_DECIDED", "Undo was already pressed for this backup.")
    _event(b["job_id"], None, "undo requested", who.email or who.name, why.strip(), backup_id=backup_id)
    tick_soon()


def _run_undo(undo: dict) -> None:
    """Puts the rows back as they were, in one piece, and checks the count."""
    backup_id = undo["backup_id"]
    try:
        data = backups.load(backup_id)
        conn = connectors.get(data["source"])
        cols, keys, rows = data["columns"], data["key_columns"], data["rows"]
        table = ".".join(conn.quote(p) for p in data["table"].split("."))
        p = conn.param
        if data["kind"] == "delete":
            sql = (f"INSERT INTO {table} ({', '.join(conn.quote(c) for c in cols)}) VALUES "
                   f"({', '.join(p(i) for i in range(len(cols)))})")
            statements = [(sql, list(r)) for r in rows]
        elif data["kind"] == "update":
            others = [c for c in cols if c.upper() not in {k.upper() for k in keys}]
            at = {c.upper(): i for i, c in enumerate(cols)}
            sets = ", ".join(f"{conn.quote(c)} = {p(i)}" for i, c in enumerate(others))
            where = " AND ".join(f"{conn.quote(k)} = {p(len(others) + j)}" for j, k in enumerate(keys))
            sql = f"UPDATE {table} SET {sets} WHERE {where}"
            statements = [(sql, [r[at[c.upper()]] for c in others] + [r[at[k.upper()]] for k in keys]) for r in rows]
        else:  # insert: remove the rows that were added
            at = {c.upper(): i for i, c in enumerate(cols)}
            where = " AND ".join(f"{conn.quote(k)} = {p(j)}" for j, k in enumerate(keys))
            statements = [(f"DELETE FROM {table} WHERE {where}", [r[at[k.upper()]] for k in keys]) for r in rows]
        agent = (request(data["job_id"]) or {}).get("agent", "*")
        plan = connectors.base.ChangePlan(statements=statements, expected_rows=len(rows))
        rq = conn.start_change(plan, monitor.hard_time_limit(agent, data["source"]))
        rq.wait(600)
        if rq.state != "finished":
            raise RuntimeError(rq.failure.kind if rq.failure else "not finished")
    except Exception as exc:
        _event(undo["job_id"], None, "undo failed", "fixed rule", f"Nothing was changed: {type(exc).__name__} {exc}"[:300],
               backup_id=backup_id)
        return
    store.execute("INSERT INTO backup_events (backup_id, event, by_whom, why) VALUES (%s, 'used for undo', %s, %s)",
                  (backup_id, undo["by_whom"], undo["why"]))
    _event(undo["job_id"], None, "undone", undo["by_whom"], undo["why"], rows=len(rows), backup_id=backup_id)
    cr = request(undo["job_id"])
    if cr:
        _mail_everyone(undo["job_id"], cr, "undone", f"Undone from backup {backup_id} by {undo['by_whom']}: "
                                                     f"{len(rows)} rows put back as they were.")

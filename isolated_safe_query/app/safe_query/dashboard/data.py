"""What the control dashboard shows (architecture section 22).

Only queries (text values hidden), statuses, decisions and the shape of results:
never real rows. The rows themselves stay with the asking agent.
"""
from __future__ import annotations

import datetime as dt
import re

from .. import access, agents, audit, config, evals, grounding, limits, monitor, ops_helper, pii, stops, store
from ..reasons import describe
from . import words

STEPS = [
    (1, "Context", "Context finder"),
    (2, "Write the query", "Query writer"),
    (3, "Guardrails", "fixed rules"),
    (4, "Check the query", "Query checker"),
    (5, "Run it", "fixed rules"),
    (6, "Final PII check", "fixed rules"),
    (7, "Check the result", "Result checker and Explainer"),
]
CHANGE_STEPS = [  # part 2: after steps 1 to 4, a change goes this way instead of steps 5 to 7
    (8, "Preview", "fixed rules and Explainer"),
    (9, "Approvals", "people"),
    (10, "Change, all in one piece", "fixed rules"),
]
MAX_TRIES = 3


def _iso(value) -> str | None:
    return value.isoformat(timespec="seconds") if isinstance(value, dt.datetime) else value


def requests(limit: int = 50) -> list[dict]:
    rows = store.query(
        "SELECT j.job_id, j.agent, j.source, j.status, j.started_at, j.updated_at, j.mailed_at, "
        "(j.masked_result ->> 'reason_code') AS reason_code, r.request, r.template, "
        "EXISTS (SELECT 1 FROM feedback f WHERE f.job_id = j.job_id) AS reported "
        "FROM query_jobs j LEFT JOIN LATERAL (SELECT request, template FROM audit_log a "
        "  WHERE a.job_id = j.job_id AND a.event = 'received' ORDER BY audit_id LIMIT 1) r ON true "
        "ORDER BY j.started_at DESC LIMIT %s", (limit,))
    names = access.display_names()
    out = []
    for r in rows:
        out.append({
            "job_id": r["job_id"], "agent": r["agent"], "source": r["source"], "status": r["status"],
            "agent_name": names.get(r["agent"], r["agent"]),
            "status_words": words.status_words(r["status"]),
            "reason_code": r["reason_code"],
            "reason_words": describe(r["reason_code"]) if r["reason_code"] else "", "request": r["request"] or (f"template: {r['template']}" if r["template"]
                                                                          else ""),
            "started": _iso(r["started_at"]),
            "finished": _iso(r["updated_at"]) if r["status"] != "running" else None,
            "started_words": words.when(r["started_at"]),
            "finished_words": words.when(r["updated_at"]) if r["status"] != "running" else "",
            "reported": r["reported"], "mailed": r["mailed_at"] is not None})
    return out


PAGE_SIZE = 50


def _day(text: str) -> dt.date | None:
    try:
        return dt.date.fromisoformat(text)
    except (TypeError, ValueError):
        return None


def agents_seen() -> list[str]:
    return [r["agent"] for r in store.query("SELECT DISTINCT agent FROM query_jobs ORDER BY agent")]


def search_requests(agent: str = "", status: str = "", reason: str = "", day_from: str = "", day_to: str = "",
                    page_no: int = 1) -> dict:
    """Every request that matches, newest first, for the developer view. A filter that makes no sense is ignored."""
    found = ("FROM query_jobs j "
             "LEFT JOIN LATERAL (SELECT request, template FROM audit_log a WHERE a.job_id = j.job_id "
             "  AND a.event = 'received' ORDER BY audit_id LIMIT 1) r ON true "
             # the result, with its reason, is kept a day; the audit log keeps the reason for good
             "LEFT JOIN LATERAL (SELECT reason_code FROM audit_log a WHERE a.job_id = j.job_id "
             "  AND a.event = 'finished' ORDER BY audit_id DESC LIMIT 1) f ON true ")
    wheres, values = [], []
    for value, where in ((agent, "j.agent = %s"), (status, "j.status = %s"),
                         (reason, "coalesce(f.reason_code, j.masked_result ->> 'reason_code') = %s"),
                         (_day(day_from), "j.started_at::date >= %s"), (_day(day_to), "j.started_at::date <= %s")):
        if value:
            wheres.append(where)
            values.append(value)
    if wheres:
        found += "WHERE " + " AND ".join(wheres) + " "
    total = store.one("SELECT count(*) AS n " + found, values)["n"]
    rows = store.query(
        "SELECT j.job_id, j.agent, j.source, j.status, j.started_at, j.updated_at, r.request, r.template, "
        "coalesce(f.reason_code, j.masked_result ->> 'reason_code') AS reason_code, "
        "(SELECT sum(coalesce(c.input_tokens, 0) + coalesce(c.output_tokens, 0)) FROM agent_calls c "
        " WHERE c.job_id = j.job_id) AS tokens " + found + "ORDER BY j.started_at DESC LIMIT %s OFFSET %s",
        [*values, PAGE_SIZE, (max(page_no, 1) - 1) * PAGE_SIZE])
    names = access.display_names()
    return {"total": total, "pages": max(1, -(-total // PAGE_SIZE)), "rows": [{
        "job_id": r["job_id"], "agent": r["agent"], "agent_name": names.get(r["agent"], r["agent"]),
        "source": r["source"], "status": r["status"], "status_words": words.status_words(r["status"]),
        "reason_code": r["reason_code"], "reason_words": describe(r["reason_code"]) if r["reason_code"] else "",
        "request": r["request"] or (f"template: {r['template']}" if r["template"] else ""),
        "started_words": words.when(r["started_at"]),
        "seconds": (r["updated_at"] - r["started_at"]).total_seconds() if r["status"] != "running" else None,
        "tokens": int(r["tokens"]) if r["tokens"] is not None else None,
        "ready_made": bool(r["template"])} for r in rows]}


def failures_by_reason(days: int = 14) -> list[dict]:
    """Why requests of the last days did not finish, most often first."""
    rows = store.query(
        "SELECT coalesce(f.reason_code, j.masked_result ->> 'reason_code') AS code, count(*) AS n FROM query_jobs j "
        "LEFT JOIN LATERAL (SELECT reason_code FROM audit_log a WHERE a.job_id = j.job_id "
        "  AND a.event = 'finished' ORDER BY audit_id DESC LIMIT 1) f ON true "
        "WHERE j.started_at > now() - make_interval(days => %s) "
        "AND coalesce(f.reason_code, j.masked_result ->> 'reason_code') IS NOT NULL "
        "GROUP BY 1 ORDER BY 2 DESC, 1", (days,))
    return [{"code": r["code"], "words": describe(r["code"]), "count": r["n"]} for r in rows]


def slowest_steps(days: int = 14) -> list[dict]:
    """The steps of the last days, the slowest on average first."""
    return store.query(
        "SELECT step_name AS name, avg(extract(epoch FROM ended_at - started_at))::float AS average_s, "
        "max(extract(epoch FROM ended_at - started_at))::float AS longest_s, count(*) AS count FROM step_events "
        "WHERE ended_at IS NOT NULL AND started_at > now() - make_interval(days => %s) "
        "GROUP BY step_name ORDER BY average_s DESC, name", (days,))


def daily(days: int = 14) -> dict:
    """Each day, oldest first. A day with no requests has no value (None), so a trend line shows a gap."""
    rows = store.query(
        "SELECT d::date AS day, count(j.job_id) AS n, "
        "count(j.job_id) FILTER (WHERE j.status = 'answered') AS answered, "
        "count(j.job_id) FILTER (WHERE j.status = 'failed') AS failed, "
        "percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM j.updated_at - j.started_at)) "
        "  FILTER (WHERE j.status NOT IN ('running', 'waiting_for_approval')) AS median_s "
        "FROM generate_series(current_date - (%s::int - 1), current_date, interval '1 day') d "
        "LEFT JOIN query_jobs j ON j.started_at >= d AND j.started_at < d + interval '1 day' "
        "GROUP BY 1 ORDER BY 1", (days,))
    return {"days": [r["day"].isoformat() for r in rows],
            "answered": [r["answered"] if r["n"] else None for r in rows],
            "failed": [r["failed"] if r["n"] else None for r in rows],
            "median_s": [round(float(r["median_s"]), 1) if r["median_s"] is not None else None for r in rows]}


def numbers() -> dict:
    today = store.query(
        "SELECT status, count(*) AS n FROM audit_log WHERE event = 'finished' AND created_at::date = current_date "
        "GROUP BY status")
    by = {r["status"]: r["n"] for r in today}
    wrong = store.one("SELECT count(*) AS n FROM feedback WHERE created_at::date = current_date")["n"]
    teams = store.query(
        "SELECT r.team, count(*) AS n FROM audit_log a JOIN access_rights r ON r.agent = a.agent "
        "WHERE a.event = 'received' AND a.created_at > now() - interval '1 hour' GROUP BY r.team ORDER BY r.team")
    last = evals.runs(1)
    score = {"right": last[0]["right_count"], "total": last[0]["total"],
             "when": _iso(last[0]["finished_at"])} if last else None
    return {"answered": by.get("answered", 0), "refused": by.get("refused", 0), "failed": by.get("failed", 0),
            "stopped": by.get("stopped", 0), "reported_wrong": wrong,
            "teams": [{"team": t["team"], "last_hour": t["n"],
                       "limit": int(limits.get("*", "*", "requests_per_hour"))} for t in teams],
            "score": score}


def stopped_everything() -> dict | None:
    s = stops.everything_stopped()
    return {"who": s["who"], "why": s["why"]} if s else None


def long_queries() -> list[dict]:
    rows = store.query("SELECT job_id, agent, source, started_at, mailed_at, mailed_to, continued_by FROM query_jobs "
                       "WHERE status = 'running' ORDER BY started_at")
    now = dt.datetime.now(dt.timezone.utc)
    return [{"job_id": r["job_id"], "agent": r["agent"], "source": r["source"],
             "minutes": round((now - r["started_at"]).total_seconds() / 60, 1),
             "mailed_to": r["mailed_to"], "continued_by": r["continued_by"],
             "continues": monitor.continues(r["job_id"])} for r in rows]


def overview() -> dict:
    return {"numbers": numbers(), "requests": requests(), "long_queries": long_queries(),
            "stopped_everything": stopped_everything(), "reports": reports(open_only=True)[:10],
            "waiting_changes": waiting_changes()}


# --- one request ----------------------------------------------------------------------------
def job(job_id: str) -> dict | None:
    j = store.one("SELECT * FROM query_jobs WHERE job_id = %s", (job_id,))
    if not j:
        return None
    received = store.one("SELECT request, why, template, source, responsible FROM audit_log "
                         "WHERE job_id = %s AND event = 'received' ORDER BY audit_id LIMIT 1", (job_id,))
    events = store.query("SELECT event_id, step, step_name, actor, try_number, started_at, ended_at, decision, "
                         "reason, detail FROM step_events WHERE job_id = %s ORDER BY event_id", (job_id,))
    result = j["masked_result"] or {}
    rows = result.get("rows") or []
    return {
        "job_id": job_id, "agent": j["agent"], "source": j["source"], "status": j["status"],
        "responsible": (received or {}).get("responsible") or access.responsible_person(j["agent"]),
        "request": (received or {}).get("request") or "", "why": j["why"] or (received or {}).get("why"),
        "template": (received or {}).get("template"),
        "started": _iso(j["started_at"]), "updated": _iso(j["updated_at"]),
        "query": j["query"], "reason_code": result.get("reason_code"), "reason": result.get("reason"),
        "clarify": result.get("clarify"),
        # The shape of the answer only: how many rows, which columns, which were hidden. Never the rows.
        "result_shape": {"rows": len(rows), "columns": list(rows[0]) if rows else [],
                         "hidden_columns": result.get("masked_columns") or [],
                         "would_be_rows": result.get("would_be_rows"),
                         "summary_given": bool(result.get("summary"))} if j["status"] != "running" else None,
        "tables_used": result.get("tables_used") or [], "assumptions": result.get("assumptions") or [],
        "stopped_by": j["stopped_by"], "stop_reason": j["stop_reason"], "mailed_to": j["mailed_to"],
        "continued_by": j["continued_by"], "continues": monitor.continues(job_id),
        "steps": picture(events, j["status"]), "events": [_event(e) for e in events],
        "ops": ops_helper.latest(job_id),
        "reports": store.query("SELECT feedback_id, reporter, why, created_at FROM feedback WHERE job_id = %s "
                               "ORDER BY feedback_id", (job_id,)),
    }


def _event(e: dict) -> dict:
    seconds = (e["ended_at"] - e["started_at"]).total_seconds() if e["ended_at"] else None
    return {"event_id": e["event_id"], "step": e["step"], "name": e["step_name"], "actor": e["actor"],
            "try": e["try_number"], "decision": e["decision"], "reason": e["reason"],
            "seconds": round(seconds, 2) if seconds is not None else None,
            "checks": [{"number": c.get("number"), "name": c.get("name"), "passed": c.get("passed"),
                        "detail": c.get("detail")} for c in ((e["detail"] or {}).get("checks") or [])]}


def picture(events: list[dict], status: str) -> list[dict]:
    """The seven steps, coloured by what happened: passed, refused, waiting or still running."""
    tries = max([e["try_number"] for e in events] or [1])
    last: dict[int, dict] = {}
    for e in events:  # steps 2 to 7 as they are in the latest try; a send-back starts them again
        if e["step"] == 1 or e["step"] >= 8 or e["try_number"] == tries:
            last[e["step"]] = e
    is_change = any(no >= 8 for no in last)
    out = []
    for no, name, who in (STEPS[:4] + CHANGE_STEPS if is_change else STEPS):
        e = last.get(no)
        if e is None:
            nxt = _next_step(last)
            nxt = 8 if is_change and nxt == 5 else nxt
            state = "running" if (status == "running" and no == nxt) or (
                status == "waiting_for_approval" and no == 9) else "waiting"
        elif e["decision"] in ("yes",):
            state = "passed"
        else:
            state = "refused"
        out.append({"step": no, "name": name, "who": who, "state": state,
                    "try": e["try_number"] if e else None, "reason": e["reason"] if e else None})
    return {"steps": out, "tries": tries, "max_tries": MAX_TRIES, "sent_back": tries > 1}


def _next_step(last: dict[int, dict]) -> int:
    if not last:
        return 1
    latest = max(last.values(), key=lambda e: e["event_id"])
    if latest["decision"] != "yes" and latest["step"] in (3, 4, 7):
        return 2  # sent back to the Query writer
    return latest["step"] + 1


def _explainer() -> str:
    return f"explainer v{agents.instructions('explainer')[0]}"


# --- plain words for one step -------------------------------------------------------------------
def plain_step(event_id: int) -> dict | None:
    cached = store.one("SELECT explanation, written_by FROM step_explanations WHERE event_id = %s "
                       "AND (written_by = 'fixed rule' OR instructions = %s) "  # older instructions: write again
                       "ORDER BY explanation_id DESC LIMIT 1", (event_id, _explainer()))
    if cached:
        return {"text": cached["explanation"], "by": cached["written_by"]}
    e = store.one("SELECT * FROM step_events WHERE event_id = %s", (event_id,))
    if not e:
        return None
    record = {"step": e["step"], "name": e["step_name"], "done_by": e["actor"], "decision": e["decision"],
              "reason": audit.hide(e["reason"]), "try": e["try_number"], "tries_allowed": MAX_TRIES,
              "checks_failed": [c.get("name") for c in ((e["detail"] or {}).get("checks") or []) if not c.get("passed")]}
    by, version = "Explainer", None
    try:
        out, version = agents.ask("explainer", agents.Summary, e["job_id"], step=record)
        text, _ = pii.mask_text(re.sub(r"^\s*summary\s*:\s*", "", out.summary.strip(), flags=re.I)[:600])
        if grounding.made_up_figures(text, record):
            raise agents.AgentAnswerUnusable("figures that are not in the record")
    except (agents.ModelUnavailable, agents.AgentAnswerUnusable, pii.PiiCheckFailed):
        by, version = "fixed rule", None
        word = {"yes": "passed", "no": "refused"}.get(e["decision"], e["decision"] or "running")
        text = (f"Step {e['step']}, {e['step_name']}: {word}."
                + (f" Reason: {record['reason']}." if record["reason"] else "")
                + (f" This was try {e['try_number']} of {MAX_TRIES}." if e["try_number"] > 1 else ""))
    finally:
        agents.flush()
    store.execute("INSERT INTO step_explanations (event_id, job_id, explanation, written_by, instructions) "
                  "VALUES (%s, %s, %s, %s, %s)", (event_id, e["job_id"], text, by,
                                                  f"explainer v{version}" if version else None))
    return {"text": text, "by": by}


def story(job_id: str) -> dict | None:
    """What happened to one request, in three or four sentences. Written once each time it moves on."""
    j = job(job_id)
    if not j:
        return None
    if j["status"] == "running":
        return {"text": "", "by": ""}
    last = max([e["event_id"] for e in j["events"]] or [0])
    cached = store.one("SELECT explanation, written_by FROM story_explanations WHERE job_id = %s "
                       "AND last_event_id = %s "
                       "AND (written_by = 'fixed rule' OR instructions = %s) "
                       "AND created_at >= (SELECT updated_at FROM query_jobs WHERE job_id = %s) "
                       "ORDER BY story_id LIMIT 1", (job_id, last, _explainer(), job_id))
    if cached:
        return {"text": cached["explanation"], "by": cached["written_by"]}
    asked = audit.hide(j["request"] or (j["template"] or "").replace("_", " ")) or "something"
    record = {"who_asked": access.display_name(j["agent"]), "asked_for": asked, "why": audit.hide(j["why"]),
              "status": words.status_words(j["status"]), "outcome": audit.hide(j["reason"]),
              "asked_back": audit.hide(j["clarify"]), "tries": j["steps"]["tries"],
              "rows_in_answer": (j["result_shape"] or {}).get("rows"),
              "steps": [{"name": e["name"], "done_by": e["actor"], "decision": e["decision"], "try": e["try"],
                         "reason": audit.hide(e["reason"])} for e in j["events"]]}
    by, version = "Explainer", None
    try:
        out, version = agents.ask("explainer", agents.Summary, job_id, story=record)
        text, _ = pii.mask_text(re.sub(r"^\s*summary\s*:\s*", "", out.summary.strip(), flags=re.I)[:900])
        if grounding.made_up_figures(text, record) or not grounding.names(text, record["who_asked"]):
            raise agents.AgentAnswerUnusable("not a story of this record")
    except (agents.ModelUnavailable, agents.AgentAnswerUnusable, pii.PiiCheckFailed):
        by, version = "fixed rule", None
        text = (f"{record['who_asked']} asked: {asked}. Outcome: {record['status']}."
                + (f" {record['outcome']}" if record["outcome"] else "")
                + (f" It took {record['tries']} tries." if record["tries"] > 1 else ""))
    finally:
        agents.flush()
    store.execute("INSERT INTO story_explanations (job_id, last_event_id, explanation, written_by, instructions) "
                  "VALUES (%s, %s, %s, %s, %s)", (job_id, last, text, by,
                                                  f"explainer v{version}" if version else None))
    return {"text": text, "by": by}


# --- reports and labels ---------------------------------------------------------------------------
def reports(open_only: bool = False) -> list[dict]:
    rows = store.query(
        "SELECT f.feedback_id, f.job_id, f.reporter, f.why, f.created_at, e.status, e.by_whom, e.reason "
        "FROM feedback f JOIN LATERAL (SELECT status, by_whom, reason FROM feedback_events x "
        "  WHERE x.feedback_id = f.feedback_id ORDER BY event_id DESC LIMIT 1) e ON true "
        "ORDER BY f.feedback_id DESC LIMIT 100")
    out = [{**r, "created_at": _iso(r["created_at"])} for r in rows]
    return [r for r in out if r["status"] == "open"] if open_only else out


def label_suggestions() -> list[dict]:
    from .. import label_helper

    return [{**s, "created_at": _iso(s.get("created_at"))} for s in label_helper.waiting()]


# --- settings ---------------------------------------------------------------------------------------
LIMIT_WORDS = {
    "record_rows": "Row limit for records",
    "summary_rows": "Row limit for summaries",
    "structure_page": "Page size for templates",
    "time_limit_s": "Time limit (seconds)",
    "quick_wait_s": "Wait before a job number (seconds)",
    "long_query_mail_s": "Mail about a long query after (seconds)",
    "requests_per_hour": "Fair use: requests per hour per team",
}


def settings() -> list[dict]:
    out = []
    for agent in sorted(a["agent"] for a in store.query("SELECT agent FROM access_rights")):
        for source in access.allowed_sources(agent):
            out.append({"agent": agent, "source": source,
                        "source_name": config.source(source).get("description", source),
                        "limits": [{"name": n, "words": w, "value": limits.get(agent, source, n),
                                    "ceiling": limits.ceilings().get(n)} for n, w in LIMIT_WORDS.items()]})
    return out


def setting_changes(limit: int = 30) -> list[dict]:
    rows = store.query("SELECT agent, source, switch, value, changed_by, why, changed_at AS created_at FROM settings "
                       "ORDER BY setting_id DESC LIMIT %s", (limit,))
    return [{**r, "created_at": _iso(r["created_at"])} for r in rows]


def source_choices() -> dict:
    """For the Agents page: each source's plain name and what can be ticked on it."""
    out = {}
    for source in config.sources():
        try:
            tables = access.choices(source)
        except Exception:
            tables = []  # the database is not reachable: the page still shows who may use what
        out[source] = {"name": config.source(source).get("description", source), "tables": tables}
    return out


# --- part 2 ---------------------------------------------------------------------------------------
def switch_rows() -> list[dict]:
    from .. import switches

    out = []
    for s in settings():
        try:
            out.append({**s, **switches.for_page(s["agent"], s["source"])})
        except Exception:
            out.append({**s, "switches": [], "numbers": [], "approvers": "?", "lists": []})
    return out


def _waiting_on(cr: dict, decided: list[dict]) -> list[str]:
    from .. import switches

    done = {d["by_whom"] for d in decided}
    return [p for p in switches.approver_lists().get(cr["approvers_list"], []) if p not in done and p != cr["responsible"]]


def approvals(me_email: str, everyone: bool) -> dict:
    """The My approvals inbox: waiting for me, I approved, I rejected, all requests."""
    from .. import switches

    rows = store.query(
        "SELECT DISTINCT ON (c.job_id) c.*, j.status FROM change_requests c JOIN query_jobs j ON j.job_id = c.job_id "
        "ORDER BY c.job_id, c.created_at DESC")
    rows.sort(key=lambda r: r["created_at"], reverse=True)
    tabs = {"waiting": [], "approved": [], "rejected": [], "all": []}
    for cr in rows[:300]:
        decided = store.query("SELECT event, by_whom, why, created_at FROM change_events WHERE job_id = %s AND "
                              "query_hash = %s AND event IN ('approved', 'rejected') ORDER BY event_id",
                              (cr["job_id"], cr["query_hash"]))
        mine = next((d["event"] for d in decided if d["by_whom"] == me_email), None)
        on_list = me_email in switches.approver_lists().get(cr["approvers_list"], [])
        item = {"job_id": cr["job_id"], "agent": cr["agent"], "source": cr["source"], "kind": cr["kind"],
                "table": cr["table_name"], "rows": cr["preview_rows"], "status": cr["status"],
                "approvals": sum(d["event"] == "approved" for d in decided), "needed": cr["approvals_needed"],
                "waiting_on": _waiting_on(cr, decided) if cr["status"] == "waiting_for_approval" else [],
                "expires_at": _iso(cr["expires_at"]), "created_at": _iso(cr["created_at"]), "mine": mine}
        if everyone or on_list or cr["responsible"] == me_email:
            tabs["all"].append(item)
        if cr["status"] == "waiting_for_approval" and on_list and not mine and cr["responsible"] != me_email:
            tabs["waiting"].append(item)
        if mine == "approved":
            tabs["approved"].append(item)
        if mine == "rejected":
            tabs["rejected"].append(item)
    return tabs


def approval(job_id: str) -> dict | None:
    from .. import changes

    cr = changes.request(job_id)
    if not cr:
        return None
    job = store.one("SELECT status FROM query_jobs WHERE job_id = %s", (job_id,))
    decided = store.query("SELECT event, by_whom, why, created_at FROM change_events WHERE job_id = %s AND "
                          "query_hash = %s AND event IN ('approved', 'rejected') ORDER BY event_id",
                          (job_id, cr["query_hash"]))
    return {**{k: (_iso(v) if isinstance(v, dt.datetime) else v) for k, v in cr.items()},
            "status": job["status"] if job else "?",
            "decided": [{**d, "created_at": _iso(d["created_at"])} for d in decided],
            "waiting_on": _waiting_on(cr, decided),
            "events": [{"event": e["event"], "by_whom": e["by_whom"], "why": e["why"], "rows": e["rows"],
                        "backup_id": e["backup_id"], "created_at": _iso(e["created_at"])}
                       for e in changes.events(job_id)]}


def waiting_changes() -> list[dict]:
    """For the overview: changes waiting for approval, and on whom they are waiting."""
    out = []
    for cr in store.query("SELECT DISTINCT ON (c.job_id) c.* FROM change_requests c JOIN query_jobs j "
                          "ON j.job_id = c.job_id WHERE j.status = 'waiting_for_approval' "
                          "ORDER BY c.job_id, c.created_at DESC LIMIT 50"):
        decided = store.query("SELECT event, by_whom FROM change_events WHERE job_id = %s AND query_hash = %s "
                              "AND event IN ('approved', 'rejected')", (cr["job_id"], cr["query_hash"]))
        out.append({"job_id": cr["job_id"], "agent": cr["agent"], "table": cr["table_name"], "kind": cr["kind"],
                    "rows": cr["preview_rows"], "waiting_on": _waiting_on(cr, decided),
                    "approvals": sum(d["event"] == "approved" for d in decided), "needed": cr["approvals_needed"]})
    return out


def backup_list() -> list[dict]:
    from .. import backups

    return [{k: (_iso(v) if isinstance(v, dt.datetime) else v) for k, v in b.items()} for b in backups.listing()]


def backup(backup_id: str) -> dict:
    from .. import backups, store as st

    b = backups.info(backup_id)
    undo = st.query("SELECT event, by_whom, why, created_at FROM change_events WHERE backup_id = %s "
                    "AND event IN ('undo requested', 'undone', 'undo failed') ORDER BY event_id", (backup_id,))
    keep = {k: b[k] for k in ("backup_id", "job_id", "source", "table_name", "kind", "row_count", "created_at",
                              "expires", "deleted", "used_for_undo")}
    return {**{k: (_iso(v) if isinstance(v, dt.datetime) else v) for k, v in keep.items()},
            "events": [{"event": e["event"], "by_whom": e["by_whom"], "why": e["why"], "created_at": _iso(e["created_at"])}
                       for e in b["events"]],
            "undo": [{**u, "created_at": _iso(u["created_at"])} for u in undo]}


# --- what waits for this person --------------------------------------------------------------------
def needs_you(me, can_reports: bool, can_labels: bool) -> dict:
    """Open approvals, wrong answers and label suggestions. 'mine' counts what this person may decide,
    'others' what waits for somebody else."""
    from .. import switches

    email = me.email or me.name
    changes_open = waiting_changes()
    on_a_list = any(email in people for people in switches.approver_lists().values())
    my_jobs = {c["job_id"] for c in approvals(email, False)["waiting"]} if on_a_list else set()
    for c in changes_open:
        c["mine"] = c["job_id"] in my_jobs
    reports_open, labels_open = reports(open_only=True), label_suggestions()
    mine = len(my_jobs) + (len(reports_open) if can_reports else 0) + (len(labels_open) if can_labels else 0)
    total = len(changes_open) + len(reports_open) + len(labels_open)
    return {"mine": mine, "others": max(total - mine, 0), "approvals": changes_open, "reports": reports_open,
            "labels": labels_open}

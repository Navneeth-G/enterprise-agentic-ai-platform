"""The seven steps (architecture section 12), as a LangGraph graph with fixed arrows.

Fixed rules decide which step runs next; no agent can skip a step or choose the next one.
A no from step 3, 4 or 7 goes back to step 2 with the reason, at most 3 times in total.
Before every step Safe Query checks whether this request, or everything, was stopped.
Every step leaves a record. Raw results are seen only inside step 5-6's fixed rules:
the saved state holds only the masked result.
"""
from __future__ import annotations

import functools
import logging
import os
import re
import time
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from . import access, agents, audit, catalog, connectors, contract, runner, search, stops, store, telemetry
from .connectors.base import QueryFailed, failure_code
from .contract import GovernedResult
from .guardrails import change_guard, sql_guard
from .reasons import Refused, describe

log = logging.getLogger("safe_query.flow")

MAX_TRIES = 3
RESULT_ROWS_FOR_CHECKER = 20
THINKING_CHECKERS = os.environ.get("AI_THINKING_CHECKERS", "true") == "true"  # the judges think first


class State(TypedDict, total=False):
    job_id: str
    agent: str
    source: str
    question: str
    why: str
    tables_hint: list[str]
    read_only: bool              # asked again from the developer view: it may not change anything
    context: dict
    examples: list[dict]
    tries: int
    query: str | None
    assumptions: list[str]
    feedback: str | None
    last_query: str | None
    safe_sql: str | None
    tables_used: list[str]
    masked_columns: list[str]
    columns: list[str]
    rows: list[dict]
    would_be_rows: int | None
    status: str | None
    reason_code: str | None
    reason: str | None
    clarify: str | None
    last_no: str | None
    summary: str | None
    versions: dict
    notes: list[str]
    change: dict | None        # part 2: the checked change (no values of private columns)
    preview: dict | None
    decision: str | None


# The guardrail settings hold functions (the database's estimate), so they stay out of the saved state.
_contexts: dict[str, Any] = {}
_guards: dict[str, Any] = {}


def _ctx(state: State):
    job = state["job_id"]
    if job not in _contexts:
        _contexts[job] = runner.guard_context(state["agent"], state["source"], catalog.catalog_labels(state["source"]))
    return _contexts[job]


def _end(status: str, code: str | None, reason: str | None = None, **more) -> dict:
    return {"status": status, "reason_code": code, "reason": reason or (describe(code) if code else None), **more}


def _guarded(step_no: int, name: str):
    """Every node: stop check first, the model being unavailable ends the request."""
    def wrap(fn):
        @functools.wraps(fn)
        def node(state: State, config=None):
            try:
                stops.check(state["job_id"])
                with telemetry.step_span(f"safe_query.step{step_no}.{name}", state["job_id"]):
                    return fn(state, config)
            except stops.Stopped as s:
                if state.get("change") and state.get("preview"):  # a change waiting or about to run: nothing changed
                    from . import changes

                    changes.end_without_change(state["job_id"], "stopped")
                return _end("stopped", "STOPPED", s.reason)
            except agents.ModelUnavailable:
                audit.step(state["job_id"], step_no, name, "agent", runner.now(), "no", "MODEL_UNAVAILABLE",
                           state.get("tries", 1))
                return _end("failed", "MODEL_UNAVAILABLE")
        return node
    return wrap


# A role this small may be read whole when the Context finder's answer can't be read.
SMALL_ROLE = 6
# How close in meaning a past question must be to be shown to the Query writer (0 to 1, measured: a reworded
# question scored 0.64, an unrelated one 0.42).
EXAMPLE_MIN = 0.6
NO_TABLE_QUESTION = ("I can't match this request to a table. Which table or topic do you mean? "
                     "You can also name the table in the request.")


# --- step 1: context ---------------------------------------------------------------------------
@_guarded(1, "context")
def context(state: State, config) -> dict:
    t = runner.now()
    try:
        ctx = _ctx(state)
    except Refused as no:
        audit.step(state["job_id"], 1, "context", "fixed rule", t, "no", no.code)
        return _end("refused", no.code, no.detail)
    except QueryFailed as exc:
        code = failure_code(exc)
        audit.step(state["job_id"], 1, "context", "fixed rule", t, "no", code)
        return _end("failed", code)
    audit.step(state["job_id"], 1, "context", "fixed rule", t, "yes", "role allows this source")

    source = state["source"]
    allowed = ctx.allowed_tables
    hint = [h for h in state.get("tables_hint") or []]
    t = runner.now()
    unclear = None
    read = {}
    if hint:  # the asking agent named its tables: they are used (only inside the role)
        chosen, joins, notes, version = catalog.usable(ctx.schema, allowed, _qualify(hint, ctx)), [], [], None
        decision = "tables named by the asking agent"
    else:
        every_entry = catalog.entries_for_role(source, ctx.schema, allowed)
        entries = catalog.fit_to_budget(state["question"], every_entry)  # a long list is shortened by meaning
        read = {"tables_read": sum("table" in e for e in entries),
                "tables_allowed": sum("table" in e for e in every_entry)}
        try:
            choice, version = agents.ask("context_finder", agents.ContextChoice, state["job_id"], config,
                                         request=state["question"], catalog_entries=entries)
            chosen = catalog.usable(ctx.schema, allowed, _qualify(choice.tables, ctx))
            joins, notes, unclear = choice.joins, choice.notes, choice.unclear
            decision = ", ".join(chosen)
        except agents.AgentAnswerUnusable:
            # With only a few tables, reading them all is safe. With many, guessing is not.
            every = catalog.role_tables(ctx.schema, allowed)
            chosen = every if len(every) <= SMALL_ROLE else []
            joins, notes, version = [], [], None
            decision = f"answer unusable: using every table of this role ({len(every)})" if chosen \
                else "answer unusable"
    if hint and not any(catalog.table_allowed(n, allowed) for n in _qualify(hint, ctx)):
        audit.step(state["job_id"], 1, "context", "fixed rule", t, "no", "TABLE_NOT_ALLOWED")
        return _end("refused", "TABLE_NOT_ALLOWED", "This agent may not reach the table named in the request.")
    versions = {**(state.get("versions") or {}), "context_finder": version}
    if not chosen:  # nothing fits: ask back, never guess (architecture section 28)
        question = audit.hide((unclear or "").strip())[:300] or NO_TABLE_QUESTION
        audit.step(state["job_id"], 1, "context", "Context finder", t, "asked back", decision or "no table matched", 1,
                   {"tables": [], "instructions": version, "question": question})
        return {"versions": versions, **_end("need_more_info", None, None, clarify=question)}
    package = catalog.package(source, ctx.schema, allowed, chosen, ctx.label_of, ctx.dialect,
                              list(ctx.source_functions), joins, notes)
    audit.step(state["job_id"], 1, "context", "Context finder", t, "yes", decision, 1,
               {"tables": [t_["table"] for t_ in package["tables"]], "instructions": version, **read})
    return {"context": package, "examples": _examples(source, state["question"]), "tries": 0, "versions": versions}


def _qualify(names: list[str], ctx) -> list[str]:
    out = []
    for n in names:
        n = n.strip().strip("[]").replace("[", "").replace("]", "")
        out.append((n if "." in n else f"{ctx.default_schema}.{n}").upper())
    return out


def _examples(source: str, question: str, k: int = 3) -> list[dict]:
    """A few verified examples that mean about the same as this request."""
    try:
        rows = store.query("SELECT question, query FROM verified_examples WHERE source = %s "
                           "ORDER BY created_at DESC LIMIT 500", (source,))
    except Exception:
        return []
    rows = list({(r["question"], r["query"]): r for r in rows}.values())  # the same example once
    try:
        picked = search.closest(question, [r["question"] for r in rows], k, at_least=EXAMPLE_MIN)
    except agents.ModelUnavailable as exc:  # without the search model, the writer works with no examples
        log.warning("no examples for this request: %s", exc)
        return []
    return [{"question": rows[i]["question"], "query": rows[i]["query"]} for i in picked]


# --- step 2: query writing ----------------------------------------------------------------------
@_guarded(2, "query writing")
def write(state: State, config) -> dict:
    t = runner.now()
    tries = state.get("tries", 0) + 1
    ctx = _ctx(state)
    limits_text = {"record_limit": ctx.record_limit, "summary_limit": ctx.summary_limit,
                   "may_change": _may_change(state)}
    try:
        out, version = agents.ask(
            "query_writer", agents.WrittenQuery, state["job_id"], config,
            request=state["question"], context=state["context"], limits=limits_text,
            verified_examples=state.get("examples"),
            a_check_said_no=({"reason": state.get("feedback"), "your_last_query": state.get("last_query")}
                             if state.get("feedback") else None))
    except agents.AgentAnswerUnusable as exc:
        audit.step(state["job_id"], 2, "query writing", "Query writer", t, "no", "unusable answer", tries)
        return {"tries": tries, "query": None, "feedback": str(exc), "last_no": "WRITER_UNUSABLE"}
    versions = {**(state.get("versions") or {}), "query_writer": version}
    if out.ask_back and not out.query:
        audit.step(state["job_id"], 2, "query writing", "Query writer", t, "asked back", None, tries,
                   {"question": audit.hide(out.ask_back)})
        return {"tries": tries, "versions": versions,
                **_end("need_more_info", None, None, clarify=out.ask_back)}
    query = (out.query or "").strip().rstrip(";").strip()
    audit.step(state["job_id"], 2, "query writing", "Query writer", t, "yes" if query else "no", None, tries,
               {"query": sql_guard.redact_sql(query, ctx.dialect) if query else None})
    return {"tries": tries, "query": query or None, "assumptions": out.assumptions[:8], "versions": versions,
            "feedback": None if query else "No query was written.", "last_no": None if query else "NO_QUERY"}


# --- step 3: guardrails --------------------------------------------------------------------------
@_guarded(3, "guardrails")
def guardrails(state: State, config) -> dict:
    t = runner.now()
    ctx = _ctx(state)
    query = state.get("query")
    if not query:
        return {"last_no": state.get("last_no") or "NO_QUERY"}
    if change_guard.is_change(query, ctx.dialect):
        return _change_guardrails(state, query, ctx, t)
    guard = sql_guard.check(query, ctx)
    _guards[state["job_id"]] = guard
    audit.step(state["job_id"], 3, "guardrails", "fixed rule", t, "yes" if guard.ok else "no", guard.code,
               state["tries"], {"checks": [c.__dict__ for c in guard.checks], "masked": guard.masked_columns})
    if not guard.ok:
        feedback = runner.masked_error(guard.database_error) if guard.database_error else guard.reason
        return {"feedback": f"{guard.code}: {feedback}", "last_query": query, "last_no": guard.code,
                "safe_sql": None, "tables_used": guard.tables}
    return {"safe_sql": guard.safe_sql, "tables_used": guard.tables, "masked_columns": guard.masked_columns,
            "last_no": None, "change": None}


# --- step 4: query check --------------------------------------------------------------------------
@_guarded(4, "query check")
def query_check(state: State, config) -> dict:
    t = runner.now()
    try:
        verdict, version = agents.ask("query_checker", agents.QueryVerdict, state["job_id"], config,
                                      think=THINKING_CHECKERS, request=state["question"], context=state["context"],
                                      query=_without_rule_limit(state["safe_sql"], _ctx(state).dialect),
                                      columns_hidden_on_purpose_by_safety_rules=(
                                          state.get("masked_columns") or "none"))
        ok, reason = verdict.answers_request, verdict.reason
    except agents.AgentAnswerUnusable:
        ok, reason, version = False, "The Query checker's answer was unusable, so it can't be confirmed.", None
    audit.step(state["job_id"], 4, "query check", "Query checker", t, "yes" if ok else "no",
               audit.hide(reason), state["tries"])
    versions = {**(state.get("versions") or {}), "query_checker": version}
    if ok:
        return {"last_no": None, "versions": versions}
    return {"last_no": "QUERY_NOT_RIGHT", "feedback": f"The Query checker said no: {reason}",
            "last_query": state["safe_sql"], "versions": versions}


# --- steps 5 and 6: execution and the final PII check ----------------------------------------------
@_guarded(5, "execution")
def execute(state: State, config) -> dict:
    ctx = _ctx(state)
    guard = _guards.get(state["job_id"])
    if guard is None or guard.safe_sql != state["safe_sql"]:  # after a restart: check it again
        guard = sql_guard.check(state["safe_sql"], ctx)
    if not guard.ok or guard.safe_sql != state["safe_sql"]:
        return {"last_no": guard.code or "CHECK_FAILED", "feedback": guard.reason, "last_query": state["safe_sql"]}
    out = runner.execute_checked(state["agent"], state["source"], guard, ctx, state["job_id"], state["tries"])
    rows = contract.rows_as_dicts(out.columns, out.rows)
    if out.status == "answered":
        return {"columns": out.columns, "rows": rows, "masked_columns": out.masked_columns,
                "tables_used": out.tables_used, "last_no": None}
    if out.reason_code == "TOO_BIG":
        return {"columns": out.columns, "rows": rows, "masked_columns": out.masked_columns,
                **_end("refused", "TOO_BIG", out.reason, would_be_rows=out.would_be_rows)}
    return _end(out.status, out.reason_code, out.reason)


# --- step 7: result check ---------------------------------------------------------------------------
@_guarded(7, "result check")
def result_check(state: State, config) -> dict:
    t = runner.now()
    try:
        verdict, version = agents.ask("result_checker", agents.ResultVerdict, state["job_id"], config,
                                      think=THINKING_CHECKERS, request=state["question"],
                                      query=_without_rule_limit(state["safe_sql"], _ctx(state).dialect),
                                      masked_result={"columns": state.get("columns"),
                                                     "rows": (state.get("rows") or [])[:RESULT_ROWS_FOR_CHECKER],
                                                     "row_count": len(state.get("rows") or [])})
        ok, reason = verdict.makes_sense, verdict.reason
    except agents.AgentAnswerUnusable:
        ok, reason, version = False, "The Result checker's answer was unusable, so it can't be confirmed.", None
    audit.step(state["job_id"], 7, "result check", "Result checker", t, "yes" if ok else "no",
               audit.hide(reason), state["tries"])
    versions = {**(state.get("versions") or {}), "result_checker": version}
    if ok:
        summary = explain(state, config)
        return {"status": "answered", "reason_code": None, "reason": None, "summary": summary,
                "versions": {**versions, "explainer": agents.instructions("explainer")[0]}}
    return {"last_no": "RESULT_NOT_RIGHT", "feedback": f"The Result checker said no: {reason}",
            "last_query": state["safe_sql"], "rows": [], "columns": [], "versions": versions}


# --- part 2: a change (architecture section 21) ---------------------------------------------------
def _may_change(state: State) -> list[str]:
    from . import switches

    if state.get("read_only"):
        return []
    try:
        return [kind for kind, name in switches.CHANGE_KINDS.items()
                if switches.on(state["agent"], state["source"], name)]
    except Exception:
        return []


def _change_guardrails(state: State, query: str, ctx, t) -> dict:
    """Step 3 for a change: the change checks, with check 11, on top of what applies from a read."""
    cc = change_guard.check(query, ctx, set(_may_change(state)))
    audit.step(state["job_id"], 3, "guardrails", "fixed rule", t, "yes" if cc.ok else "no", cc.code,
               state["tries"], {"checks": [c.__dict__ for c in cc.checks], "change": cc.kind})
    if not cc.ok:
        return {"feedback": f"{cc.code}: {cc.reason}", "last_query": query, "last_no": cc.code, "safe_sql": None,
                "change": None}
    change = {k: getattr(cc, k) for k in ("kind", "table", "sql", "query_hash", "columns", "set_columns",
                                          "where_sql", "count_sql", "examples_sql", "insert_rows",
                                          "insert_select_sql")}
    return {"safe_sql": cc.sql, "tables_used": [cc.table], "masked_columns": [], "last_no": None, "change": change}


def _change_check(state: State) -> change_guard.ChangeCheck:
    """After a restart the change is checked again: only a change that passes now can go on."""
    cc = change_guard.check(state["change"]["sql"], _ctx(state), set(_may_change(state)))
    if not cc.ok or cc.query_hash != state["change"]["query_hash"]:
        raise Refused(cc.code or "QUERY_CHANGED", cc.reason or describe("QUERY_CHANGED"))
    return cc


@_guarded(8, "preview")
def preview(state: State, config) -> dict:
    from . import changes

    t = runner.now()
    try:
        cc = _change_check(state)
        pv = changes.preview(state["agent"], state["source"], cc, _ctx(state), state["job_id"], state["question"])
    except Refused as no:
        audit.step(state["job_id"], 8, "preview", "fixed rule", t, "no", no.code)
        return _end("refused", no.code, no.detail)
    except QueryFailed as exc:
        audit.step(state["job_id"], 8, "preview", "fixed rule", t, "no", exc.kind)
        return _end("stopped" if exc.kind in ("STOPPED", "TIME_LIMIT") else "failed",
                    exc.kind if exc.kind in ("STOPPED", "TIME_LIMIT") else failure_code(exc, "DATABASE_ERROR"))
    changes.record_request(state["job_id"], state["agent"], state["source"], cc, pv, state.get("why") or "")
    audit.step(state["job_id"], 8, "preview", "fixed rule and Explainer", t, "yes",
               f"{pv['rows']} rows, {pv['approvals_needed']} approvals needed", 1,
               {"query": pv["query_shown"], "rows": pv["rows"], "size_limit_hit": pv["size_limit_hit"]})
    small = {k: pv[k] for k in ("rows", "approvals_needed", "size_limit_hit", "backup_on", "description",
                                "query_shown")}
    return {"preview": small, "summary": pv["description"]}


@_guarded(9, "approvals")
def approvals(state: State, config) -> dict:
    """Waits for people. The request pauses here, saved, until a fixed rule resumes it with the decision."""
    from . import changes

    if state["preview"]["approvals_needed"] == 0:
        return {"decision": "approved"}
    decided = changes.decision(state["job_id"])
    if decided is None:
        changes.mail_approvers(state["job_id"])
        decided = interrupt({"waiting_for": state["preview"]["approvals_needed"]})
    audit.step(state["job_id"], 9, "approvals", "people", runner.now(), "yes" if decided == "approved" else "no",
               decided)
    return {"decision": decided}


@_guarded(10, "change")
def change(state: State, config) -> dict:
    from . import changes

    t = runner.now()
    done = [e for e in changes.events(state["job_id"]) if e["query_hash"] == state["change"]["query_hash"]
            and e["event"] == "changed"]
    if done:  # already changed before a restart: never twice
        out = {"status": "answered", "reason_code": None, "rows": done[0]["rows"], "backup_id": done[0]["backup_id"],
               "reason": f"{done[0]['rows']} rows changed."}
    elif state.get("decision") != "approved":
        out = changes.end_without_change(state["job_id"], state.get("decision") or "stopped")
    else:
        try:
            _change_check(state)
            out = changes.apply(state["agent"], state["source"], state["change"], state["job_id"])
        except Refused as no:
            out = {"status": "refused", "reason_code": no.code, "reason": no.detail, "rows": 0, "backup_id": None}
    audit.step(state["job_id"], 10, "change", "fixed rule", t, "yes" if out["status"] == "answered" else "no",
               out["reason_code"], 1, {"rows": out["rows"], "backup": out["backup_id"]})
    notes = [f"rows changed: {out['rows']}"] + ([f"backup: {out['backup_id']}"] if out["backup_id"] else [])
    if out["status"] == "answered" and not out["backup_id"]:
        notes.append("no backup, this can't be undone")
    return {**_end(out["status"], out["reason_code"], out["reason"]), "notes": notes}


def _after_query_check(state: State) -> str:
    route = _after("execute")(state)
    return "preview" if route == "execute" and state.get("change") else route


# --- the fixed arrows -----------------------------------------------------------------------------
def _after(next_step: str):
    def route(state: State) -> str:
        if state.get("status"):
            return "finish"
        if state.get("last_no"):
            return "write" if state.get("tries", 0) < MAX_TRIES else "give_up"
        return next_step
    return route


def give_up(state: State) -> dict:
    code = state.get("last_no") or "NO_GOOD_QUERY"
    return _end("failed", code, f"{describe('NO_GOOD_QUERY')} Last reason: {state.get('feedback') or describe(code)}")


def finish(state: State) -> dict:
    return {}


@functools.lru_cache(maxsize=1)
def graph():
    g = StateGraph(State)
    for name, fn in (("context", context), ("write", write), ("guardrails", guardrails),
                     ("query_check", query_check), ("execute", execute), ("result_check", result_check),
                     ("preview", preview), ("approvals", approvals), ("change", change),
                     ("give_up", give_up), ("finish", finish)):
        g.add_node(name, fn)
    g.add_edge(START, "context")
    g.add_conditional_edges("context", _after("write"), ["write", "finish", "give_up"])
    g.add_conditional_edges("write", _after("guardrails"), ["guardrails", "write", "finish", "give_up"])
    g.add_conditional_edges("guardrails", _after("query_check"), ["query_check", "write", "finish", "give_up"])
    g.add_conditional_edges("query_check", _after_query_check, ["execute", "preview", "write", "finish", "give_up"])
    g.add_conditional_edges("preview", _after("approvals"), ["approvals", "finish"])
    g.add_conditional_edges("approvals", _after("change"), ["change", "finish"])
    g.add_edge("change", "finish")
    g.add_conditional_edges("execute", _after("result_check"), ["result_check", "write", "finish", "give_up"])
    g.add_conditional_edges("result_check", _after("finish"), ["finish", "write", "give_up"])
    g.add_edge("give_up", "finish")
    g.add_edge("finish", END)
    return g.compile(checkpointer=_checkpointer())


def _checkpointer():
    """Each request's state is saved in Safe Query's own PostgreSQL (schema langgraph)."""
    from langgraph.checkpoint.postgres import PostgresSaver

    return PostgresSaver(store.langgraph_pool())


# --- the way in -----------------------------------------------------------------------------------
def ask(agent: str, req, source: str | None, job_id: str, read_only: bool = False,
        own_why: str | None = None) -> GovernedResult:
    started = time.time()
    try:
        audit.record(job_id, "received", agent=agent, responsible=access.responsible_person(agent),
                     request=audit.hide(req.question), why=own_why or audit.hide(req.why), source=source,
                     status="received")
    except Exception:
        return GovernedResult(status="failed", job_id=job_id, reason_code="AUDIT_UNAVAILABLE",
                              reason=describe("AUDIT_UNAVAILABLE"))
    if not source:
        result = GovernedResult(status="need_more_info", job_id=job_id,
                                clarify="Which source? This agent may use: " + ", ".join(access.allowed_sources(agent)))
        _finish_record(result, agent, source, started)
        return result

    state: State = {"job_id": job_id, "agent": agent, "source": source, "question": req.question,
                    "why": req.why, "tables_hint": req.tables or [], "read_only": read_only}
    return _invoke(job_id, agent, source, state, started)


def resume(job_id: str, agent: str, source: str) -> GovernedResult:
    """Picks up a request that a restart left behind, from its last saved step (section 28)."""
    return _invoke(job_id, agent, source, None, time.time())


def resume_change(job_id: str, agent: str, source: str, decision: str) -> GovernedResult:
    """Part 2: the people decided (or time ran out). The paused request goes on from where it waited."""
    return _invoke(job_id, agent, source, Command(resume=decision), time.time())


def record_error(job_id: str, exc: Exception) -> None:
    """An error nobody expected goes on the request's timeline, as step 0."""
    try:
        # quoted text in an error is often a value from the data: it is not kept
        said = audit.hide(re.sub(r"'[^']*'", "'?'", str(exc)[:500]))
        audit.step(job_id, 0, "error", "fixed rule", runner.now(), "no", f"{type(exc).__name__}: {said}")
    except Exception:
        log.warning("could not record the error of %s", job_id, exc_info=True)


def _invoke(job_id: str, agent: str, source: str, state, started: float) -> GovernedResult:
    config = {"configurable": {"thread_id": job_id}, "callbacks": agents.callbacks(job_id, "flow"),
              "run_name": "safe-query-request", "recursion_limit": 40,
              "metadata": {"langfuse_session_id": job_id, "langfuse_user_id": agent,
                           "langfuse_tags": ["flow", source]}}
    try:
        if state is None and not graph().get_state(config).values:
            final = _end("failed", "LEFT_BEHIND")
        else:
            final = graph().invoke(state, config=config)
    except Exception as exc:
        log.exception("the flow failed for %s", job_id)
        record_error(job_id, exc)
        final = _end("failed", "INTERNAL_ERROR")
    finally:
        _contexts.pop(job_id, None)
        _guards.pop(job_id, None)
        agents.flush()

    waiting = bool(final.get("__interrupt__"))
    if waiting:  # paused for people: saved in the checkpoint until a fixed rule resumes it
        pv = final.get("preview") or {}
        final = {**final, "status": "waiting_for_approval", "reason_code": None,
                 "reason": f"Waiting for {pv.get('approvals_needed')} approval(s). {pv.get('rows')} rows would change.",
                 "notes": [f"rows it will touch: {pv.get('rows')}", f"approvals needed: {pv.get('approvals_needed')}"]
                 + ([] if pv.get("backup_on", True) else ["no backup, this can't be undone"])}
    if final.get("change") and final.get("safe_sql"):  # a change is shown with text values hidden
        final = {**final, "safe_sql": (final.get("preview") or {}).get("query_shown") or final["safe_sql"]}
    result = GovernedResult(
        status=final.get("status") or "failed", job_id=job_id, notes=final.get("notes") or [], rows=final.get("rows") or [],
        query=final.get("safe_sql"), tables_used=final.get("tables_used") or [],
        masked_columns=final.get("masked_columns") or [],
        assumptions=(final.get("assumptions") or []) + _less_sure_used(final),
        summary=final.get("summary"),
        reason_code=final.get("reason_code"), reason=final.get("reason"), clarify=final.get("clarify"),
        would_be_rows=final.get("would_be_rows"))
    if result.status not in ("answered",) and result.reason_code != "TOO_BIG":
        result.rows = []
    _finish_record(result, agent, source, started, final)
    return result


def _finish_record(result: GovernedResult, agent: str, source: str | None, started: float,
                   final: dict | None = None) -> None:
    dialect = connectors.get(source).dialect if source else "tsql"
    audit.record(result.job_id, "finished", agent=agent, source=source,
                 query=sql_guard.redact_sql(result.query, dialect) if result.query else None,
                 tables_used=result.tables_used, status=result.status, reason_code=result.reason_code,
                 result_summary=audit.summary_of(len(result.rows), list(result.rows[0]) if result.rows else [],
                                                 result.masked_columns) if result.rows else None,
                 rows_returned=len(result.rows), masked_columns=result.masked_columns,
                 duration_ms=int((time.time() - started) * 1000))


def _less_sure_used(final: dict) -> list[str]:
    """Only the less-sure meanings of columns the query really uses."""
    query = (final.get("safe_sql") or "").lower()
    out = []
    for note in (final.get("context") or {}).get("less_sure") or []:
        name = note.split(" ", 1)[0]
        column = name.split(".")[-1].lower()
        if (" means:" not in note and name.lower() in query) or (" means:" in note and re.search(rf"\b{column}\b", query)):
            out.append(note)
    return out


def _without_rule_limit(sql: str, dialect: str) -> str:
    """The checkers judge meaning. The row limit is added by fixed rules on purpose, so they
    see the checked query without it (the limit itself is enforced by the rules, not by them)."""
    try:
        import sqlglot
        from sqlglot import exp

        tree = sqlglot.parse_one(sql, read=dialect)
        if isinstance(tree, exp.Query) and not tree.args.get("order"):
            tree.set("limit", None)
            tree.set("fetch", None)
            tree.set("offset", None)
        elif isinstance(tree, exp.Query) and tree.args.get("limit") is not None:
            return sql  # "the top N" may be part of the meaning: keep it
        return tree.sql(dialect=dialect)
    except Exception:
        return sql


def explain(state: State, config=None) -> str | None:
    """Step 7, second part: the Explainer writes the summary from the masked result only.
    The summary goes through the final PII check too. Without a summary the answer still goes out."""
    from . import grounding, pii

    t = runner.now()
    given = {"request": state["question"], "query": state.get("safe_sql"), "assumptions": state.get("assumptions"),
             "masked_result": {"columns": state.get("columns"),
                               "rows": (state.get("rows") or [])[:RESULT_ROWS_FOR_CHECKER],
                               "row_count": len(state.get("rows") or [])}}
    try:
        out, _ = agents.ask("explainer", agents.Summary, state["job_id"], config, **given)
        text = re.sub(r"^\s*summary\s*:\s*", "", out.summary.strip(), flags=re.I)[:1000]
        summary, kinds = pii.mask_text(text)
    except (agents.ModelUnavailable, agents.AgentAnswerUnusable, pii.PiiCheckFailed) as exc:
        audit.step(state["job_id"], 7, "summary", "Explainer", t, "no", type(exc).__name__, state.get("tries", 1))
        return None
    if grounding.made_up_figures(text, given):
        audit.step(state["job_id"], 7, "summary", "fixed rule", t, "yes",
                   "summary left out: it gave figures that were not in the result", state.get("tries", 1))
        return None
    audit.step(state["job_id"], 7, "summary", "Explainer", t, "yes",
               f"{len(kinds)} kinds of private value hidden" if kinds else None, state.get("tries", 1))
    return summary


def summarize(job_id: str, request: str, query: str | None, columns: list[str], rows: list[dict]) -> str | None:
    """For templates: the Explainer, only when a summary is wanted."""
    return explain({"job_id": job_id, "question": request, "safe_sql": query, "columns": columns, "rows": rows,
                    "tries": 1})

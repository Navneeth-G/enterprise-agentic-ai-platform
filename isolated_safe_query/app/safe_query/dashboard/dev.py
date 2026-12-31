"""The developer view: everything about what the agents did, for developers and tech leads."""
from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlencode

from fastapi import Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from .. import agents, evals, feedback, health, records, store, work
from ..reasons import REASONS, Refused
from ..signin import Identity
from ..templates import TEMPLATES as QUERY_TEMPLATES
from . import _back, _check_form, app, charts, data, page, person, timeline, words

DEVELOPER_GROUPS = ("developers", "tech-leads")
VIEWS = {"simple": "/", "developer": "/dev/requests"}  # each view's first page
EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "team_agent.py"


def developer(request: Request) -> Identity:
    who = person(request)
    if not who.in_group(*DEVELOPER_GROUPS):
        raise Refused("NOT_ALLOWED")
    return who


@app.get("/view/{name}")
def choose_view(request: Request, name: str):
    if name == "developer":
        developer(request)
    else:
        person(request)
    if name not in VIEWS:
        raise Refused("NOT_ALLOWED", "There is no view with that name.")
    request.session["view"] = name
    return RedirectResponse(VIEWS[name], status_code=303)


@app.get("/dev/requests", response_class=HTMLResponse)
def requests_page(request: Request, agent: str = "", status: str = "", reason: str = "", day_from: str = "",
                  day_to: str = "", page_no: str = "1"):
    developer(request)
    chosen = {"agent": agent, "status": status, "reason": reason, "day_from": day_from, "day_to": day_to}
    number = int(page_no) if page_no.isdigit() else 1
    found = data.search_requests(**chosen, page_no=number)
    return page(request, "dev_requests.html", chosen=chosen, page_no=max(number, 1), statuses=words.STATUS_WORDS,
                reasons=REASONS, agents_seen=data.agents_seen(),
                query=urlencode({k: v for k, v in chosen.items() if v}), **found)


@app.get("/dev/requests/{job_id}", response_class=HTMLResponse)
def request_page(request: Request, job_id: str, step: str = ""):
    developer(request)
    built = timeline.build(job_id)
    if not built:
        if not store.one("SELECT 1 FROM work_requests WHERE job_id = %s AND finished_at IS NULL", (job_id,)):
            raise Refused("UNKNOWN_JOB")
        return page(request, "dev_waiting.html", job_id=job_id)
    return page(request, "dev_request.html", t=built, opened=int(step) if step.isdigit() else None,
                can_ask_again=work.why_not_again(job_id) is None, asked_from=work.asked_from(job_id),
                ai_records=os.environ.get("AI_RECORDS_URL", "").rstrip("/"),
                traces=os.environ.get("TRACES_URL", "").rstrip("/"))


def _pressed(request: Request, csrf: str) -> Identity:
    """Who pressed a developer's button: only a developer, from a fresh page."""
    _check_form(request, csrf)
    return developer(request)


@app.post("/dev/requests/{job_id}/again")
def ask_again(request: Request, job_id: str, csrf: str = Form("")):
    new = work.ask_again(job_id, _pressed(request, csrf).name)  # the name: an email would be hidden in the records
    return _back(f"/dev/requests/{new}", "asked-again")


@app.post("/dev/requests/{job_id}/test")
def add_test(request: Request, job_id: str, right_query: str = Form(""), csrf: str = Form("")):
    who = _pressed(request, csrf)
    feedback.add_test(job_id, right_query.strip(), who.email or who.name)
    return _back(f"/dev/requests/{job_id}", "added-to-the-tests")


# --- the agents --------------------------------------------------------------------------------
@app.get("/dev/agents", response_class=HTMLResponse)
def agents_page_dev(request: Request):
    developer(request)
    stats = {s["agent"]: s for s in records.agent_stats()}
    none = {"calls": 0, "failures": 0, "avg_s": 0.0, "input_tokens": 0, "output_tokens": 0}
    rows = [{**stats.get(key, none), "agent": key, "name": name, "job": job, "version": agents.instructions(key)[0]}
            for key, (name, job) in words.AGENT_JOBS.items()]
    return page(request, "dev_agents.html", rows=rows)


@app.get("/dev/agents/{agent}", response_class=HTMLResponse)
def agent_page(request: Request, agent: str):
    developer(request)
    if agent not in words.AGENT_JOBS:  # only these names are ever opened
        raise Refused("NOT_ALLOWED", "There is no agent with that name.")
    name, job = words.AGENT_JOBS[agent]
    version, text = agents.instructions(agent)
    return page(request, "dev_agent.html", agent_name=name, job=job, version=version, text=text,
                worst=records.worst(agent))


# --- quality -----------------------------------------------------------------------------------
@app.get("/dev/quality", response_class=HTMLResponse)
def quality_page(request: Request):
    developer(request)
    rows = evals.runs()  # newest first
    latest = rows[0] if rows else None
    scores = [100 * r["right_count"] / r["total"] if r["total"] else None for r in reversed(rows)]
    return page(request, "dev_quality.html", rows=rows, latest=latest, running=work.waiting("test_run"),
                trend=charts.trend_svg(scores, "Right answers in each run, %"),
                wrong=[c for c in evals.cases(latest["run_id"]) if not c["is_right"]] if latest else [])


@app.post("/dev/quality/run")
def run_tests(request: Request, csrf: str = Form("")):
    work.add("test_run", _pressed(request, csrf).name)
    return _back("/dev/quality", "test-run-asked-for")


# --- health ------------------------------------------------------------------------------------
def _numbers(values: list) -> str:
    """What a trend line shows, in figures."""
    known = [v for v in values if v is not None]
    return f"latest {known[-1]:g} · highest {max(known):g}" if known else "nothing yet"


@app.get("/dev/health", response_class=HTMLResponse)
def health_page(request: Request):
    developer(request)
    seen, parts = data.daily(), health.latest()
    trends = [(label, charts.trend_svg(seen[key], label), _numbers(seen[key])) for label, key in (
        ("Answered each day", "answered"), ("Failed each day", "failed"), ("Median seconds each day", "median_s"))]
    return page(request, "dev_health.html", parts=parts, now_is=health.summary(parts), trends=trends,
                failures=data.failures_by_reason(), steps=data.slowest_steps())


# --- connect -----------------------------------------------------------------------------------
@app.get("/dev/connect", response_class=HTMLResponse)
def connect_page(request: Request):
    developer(request)
    return page(request, "dev_connect.html", example=EXAMPLE.read_text(encoding="utf-8"),
                front_door=os.environ.get("FRONT_DOOR_URL", "").rstrip("/"),
                ai_records=os.environ.get("AI_RECORDS_URL", "").rstrip("/"),
                traces=os.environ.get("TRACES_URL", "").rstrip("/"),
                query_templates=QUERY_TEMPLATES, reasons=REASONS)

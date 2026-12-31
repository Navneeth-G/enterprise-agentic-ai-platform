"""The control dashboard (architecture section 22). Its own container, the same image.

People sign in with the company sign-in (on the PC: the stand-in, Keycloak) through the
browser. Everything they press goes through the same fixed rules as everywhere else
(controls, feedback, label decisions, limits), with who, when and why saved.

Who may do what (my call, where section 34 leaves it open):
- See the dashboard: everyone signed in who is in one of Safe Query's groups.
- Stop this request, Continue, "This is wrong": everyone except viewers.
- Stop everything, Resume: managers and tech leads.
- Confirm or turn down a reported wrong answer: developers, data owners and tech leads.
- Decide on the Label helper's suggestions: data owners and tech leads.
- Change limits and switches on the settings page: managers. Others see the page but can't press anything.
- Part 2: approve or reject a change: people on that agent's approvers list (and in the sign-in group of the
  same name), never the person responsible for the asking agent. Keep a backup longer or Undo from it:
  managers, tech leads and approvers.
"""
from __future__ import annotations

import logging
import os
import secrets
from pathlib import Path

import jinja2
from authlib.integrations.starlette_client import OAuth, OAuthError
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from .. import access, backups, changes, controls, feedback, label_helper, limits, ops_helper, secret_store, switches, telemetry
from ..reasons import Refused, describe
from ..signin import Identity, groups_of
from . import data, try_it, words

log = logging.getLogger(__name__)
HERE = Path(__file__).parent

GROUPS = ("managers", "tech-leads", "approvers", "developers", "viewers", "data-owners")
CAN_CONFIRM_REPORTS = ("developers", "data-owners", "tech-leads")
CAN_DECIDE_LABELS = ("data-owners", "tech-leads")
CAN_CHANGE_SETTINGS = ("managers",)
CAN_ASK_OPS_HELPER = ("tech-leads", "managers")

DASHBOARD_URL = os.environ.get("DASHBOARD_URL", "http://localhost:8090").rstrip("/")
SIGN_IN_INTERNAL = os.environ.get("SIGN_IN_INTERNAL_URL", "http://sign-in:8080/realms/safe-query")

oauth = OAuth()
oauth.register(
    "company", client_id=os.environ.get("DASHBOARD_CLIENT_ID", "safe-query-dashboard"),
    client_secret=secret_store.fetch("DASHBOARD_CLIENT_SECRET"),
    # Read from inside Docker; the browser is sent to the sign-in's own public address.
    server_metadata_url=f"{SIGN_IN_INTERNAL}/.well-known/openid-configuration",
    client_kwargs={"scope": "openid email profile", "code_challenge_method": "S256"})

app = FastAPI(title="Safe Query control dashboard", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(SessionMiddleware, secret_key=secret_store.fetch("DASHBOARD_SESSION_SECRET"),
                   session_cookie="sq_dashboard", max_age=8 * 3600, same_site="lax", https_only=False)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(env=jinja2.Environment(loader=jinja2.FileSystemLoader(HERE / "templates"),
                                                   autoescape=True))
templates.env.filters.update(when=words.when, duration=words.duration, status_words=words.status_words,
                             settings_sentence=words.settings_sentence)


@app.on_event("startup")
def _startup() -> None:
    telemetry.setup()


# --- who is signed in -----------------------------------------------------------------------------
class NotSignedIn(Exception):
    pass


def person(request: Request) -> Identity:
    p = request.session.get("person")
    if not p:
        raise NotSignedIn()
    return Identity("person", p["name"], tuple(p["groups"]), p["email"])


def _csrf(request: Request) -> str:
    if "csrf" not in request.session:
        request.session["csrf"] = secrets.token_urlsafe(24)
    return request.session["csrf"]


def _check_form(request: Request, token: str) -> Identity:
    who = person(request)
    if not token or token != request.session.get("csrf"):
        raise Refused("NOT_ALLOWED", "This form is out of date. Please open the page again.")
    return who


@app.exception_handler(NotSignedIn)
async def _to_sign_in(request: Request, exc: NotSignedIn):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"reason_code": "NOT_SIGNED_IN", "reason": describe("NOT_SIGNED_IN")}, status_code=401)
    request.session["next"] = str(request.url.path) + (f"?{request.url.query}" if request.url.query else "")
    return RedirectResponse("/login", status_code=303)


@app.exception_handler(Refused)
async def _refused(request: Request, exc: Refused):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"reason_code": exc.code, "reason": exc.detail}, status_code=403)
    return page(request, "message.html", title="Not done", message=exc.detail, code=exc.code, status_code=403)


def page(request: Request, name: str, status_code: int = 200, **context):
    p = request.session.get("person")
    me = Identity("person", p["name"], tuple(p["groups"]), p["email"]) if p else None
    if me and "needs" not in context:
        context["needs"] = data.needs_you(me, me.in_group(*CAN_CONFIRM_REPORTS), me.in_group(*CAN_DECIDE_LABELS))
    context["names"] = access.display_names() if me else {}
    context.update(me=me, csrf=_csrf(request) if p else None,
                   can={"press": bool(me and me.in_group(*controls.TEAM)),
                        "stop_everything": bool(me and me.in_group(*controls.STOP_EVERYTHING)),
                        "confirm_reports": bool(me and me.in_group(*CAN_CONFIRM_REPORTS)),
                        "decide_labels": bool(me and me.in_group(*CAN_DECIDE_LABELS)),
                        "change_settings": bool(me and me.in_group(*CAN_CHANGE_SETTINGS)),
                        "ask_ops": bool(me and me.in_group(*CAN_ASK_OPS_HELPER)),
                        "keep_or_undo": bool(me and me.in_group(*backups.CAN_KEEP_OR_UNDO)),
                        "see_all_approvals": bool(me and me.in_group("managers")),
                        "developer": bool(me and me.in_group(*dev.DEVELOPER_GROUPS)),
                        "try_it": bool(me and me.in_group(*try_it.CAN_USE) and try_it.available())})
    return templates.TemplateResponse(request, name, context, status_code=status_code)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/login")
async def login(request: Request):
    return await oauth.company.authorize_redirect(request, f"{DASHBOARD_URL}/auth")


@app.get("/auth")
async def auth(request: Request):
    try:
        token = await oauth.company.authorize_access_token(request)
    except OAuthError as exc:
        log.warning("sign-in failed: %s", exc.error)
        return page(request, "message.html", title="Sign-in failed", message="Please try again.", status_code=401)
    info = token.get("userinfo") or {}
    groups = list(groups_of(info))
    if not set(groups) & set(GROUPS):
        return page(request, "message.html", title="No access",
                    message="You are signed in, but not in any Safe Query group.", status_code=403)
    request.session["person"] = {"name": info.get("preferred_username"), "email": info.get("email"),
                                 "groups": groups}
    _csrf(request)
    return RedirectResponse(request.session.pop("next", "/"), status_code=303)


@app.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/signed-out", status_code=303)


@app.get("/signed-out", response_class=HTMLResponse)
def signed_out(request: Request):
    return page(request, "message.html", title="Signed out", message="You are signed out.")


# --- pages ------------------------------------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
def overview(request: Request):
    person(request)
    return page(request, "overview.html", **data.overview())


@app.get("/api/overview")
def api_overview(request: Request):
    person(request)
    return data.overview()


def _may_try(who: Identity) -> None:
    if not (who.in_group(*try_it.CAN_USE) and try_it.available()):
        raise Refused("NOT_ALLOWED", "The test page is switched off, or it is not for your group.")


@app.get("/try", response_class=HTMLResponse)
def try_page(request: Request):
    _may_try(person(request))
    return page(request, "try.html", sources=try_it.named_sources(), examples=try_it.EXAMPLES, recent=try_it.recent())


@app.post("/try")
def try_ask(request: Request, question: str = Form(""), source: str = Form(""), csrf: str = Form("")):
    who = _check_form(request, csrf)
    _may_try(who)
    return _back(f"/jobs/{try_it.ask(who, question, source)}")


@app.post("/settings/try-page")
def switch_try_page(request: Request, value: str = Form(""), why: str = Form(""), csrf: str = Form("")):
    try_it.switch(_check_form(request, csrf), value, why)
    return _back("/settings", "saved")


@app.get("/jobs/{job_id}", response_class=HTMLResponse)
def job_page(request: Request, job_id: str, action: str | None = None):
    who = person(request)
    j = data.job(job_id)
    if not j:
        raise Refused("UNKNOWN_JOB")
    answer = None  # a test question's answer is shown while the test page is on; other answers never are
    if j["agent"] == try_it.AGENT and j["status"] != "running" and who.in_group(*try_it.CAN_USE) and try_it.available():
        answer = try_it.answer(job_id)
    return page(request, "job.html", job=j, action=action if action in ("stop", "continue") else None, answer=answer,
                test_question=j["agent"] == try_it.AGENT,
                ai_records=os.environ.get("AI_RECORDS_URL", "").rstrip("/"))


@app.get("/api/jobs/{job_id}")
def api_job(request: Request, job_id: str):
    person(request)
    j = data.job(job_id)
    if not j:
        raise Refused("UNKNOWN_JOB")
    return j


@app.get("/api/jobs/{job_id}/story")
def api_story(request: Request, job_id: str):
    person(request)
    out = data.story(job_id)
    if not out:
        raise Refused("UNKNOWN_JOB")
    return out


@app.get("/api/steps/{event_id}/plain")
def api_plain_step(request: Request, event_id: int):
    person(request)
    out = data.plain_step(event_id)
    if not out:
        raise Refused("UNKNOWN_JOB")
    return out


def _from_needs_you(back: str, otherwise: str) -> str:
    """A decision made on the Needs you page goes back there. No other address is accepted."""
    return "/needs-you" if back == "/needs-you" else otherwise


def _back(path: str, note: str | None = None):
    return RedirectResponse(path + (f"?done={note}" if note else ""), status_code=303)


@app.post("/jobs/{job_id}/stop")
def stop_job(request: Request, job_id: str, why: str = Form(""), csrf: str = Form("")):
    controls.stop_request(_check_form(request, csrf), job_id, why)
    return _back(f"/jobs/{job_id}", "stopped")


@app.post("/jobs/{job_id}/continue")
def continue_job(request: Request, job_id: str, why: str = Form(""), csrf: str = Form("")):
    controls.continue_request(_check_form(request, csrf), job_id, why)
    return _back(f"/jobs/{job_id}", "continued")


@app.post("/jobs/{job_id}/wrong")
def report_wrong(request: Request, job_id: str, why: str = Form(""), csrf: str = Form("")):
    who = _check_form(request, csrf)
    if not who.in_group(*controls.TEAM):
        raise Refused("NOT_ALLOWED")
    if len(why.strip()) < 3:
        raise Refused("REASON_NEEDED")
    if not data.job(job_id):
        raise Refused("UNKNOWN_JOB")
    feedback.report(job_id, who.email or who.name, why.strip())
    return _back(f"/jobs/{job_id}", "reported")


@app.post("/jobs/{job_id}/ops")
def ask_ops_helper(request: Request, job_id: str, csrf: str = Form("")):
    who = _check_form(request, csrf)
    if not who.in_group(*CAN_ASK_OPS_HELPER):
        raise Refused("NOT_ALLOWED")
    ops_helper.explain(job_id)
    return _back(f"/jobs/{job_id}")


@app.post("/stop-everything")
def stop_everything(request: Request, why: str = Form(""), csrf: str = Form("")):
    controls.stop_everything(_check_form(request, csrf), why)
    return _back("/", "stopped-everything")


@app.post("/resume")
def resume(request: Request, why: str = Form(""), csrf: str = Form("")):
    controls.resume(_check_form(request, csrf), why)
    return _back("/", "resumed")


@app.get("/how-it-works", response_class=HTMLResponse)
def how_page(request: Request):
    person(request)
    return page(request, "how.html", score=data.numbers().get("score"))


@app.get("/needs-you", response_class=HTMLResponse)
def needs_you_page(request: Request):
    person(request)
    return page(request, "needs_you.html")


@app.get("/reports", response_class=HTMLResponse)
def reports_page(request: Request):
    person(request)
    return page(request, "reports.html", reports=data.reports())


@app.post("/reports/{feedback_id}/confirm")
def confirm_report(request: Request, feedback_id: int, right_query: str = Form(""), why: str = Form(""),
                   meaning_fix: str = Form(""), csrf: str = Form("")):
    who = _check_form(request, csrf)
    if not who.in_group(*CAN_CONFIRM_REPORTS):
        raise Refused("NOT_ALLOWED")
    out = feedback.confirm(feedback_id, who.email or who.name, right_query, why, meaning_fix or None)
    if out.get("status") == "refused":
        raise Refused(out.get("reason_code") or "CHECK_FAILED", out.get("reason"))
    return _back(_from_needs_you(back, "/reports"), "confirmed")


@app.post("/reports/{feedback_id}/turn-down")
def turn_down_report(request: Request, feedback_id: int, why: str = Form(""), csrf: str = Form(""),
                     back: str = Form("")):
    who = _check_form(request, csrf)
    if not who.in_group(*CAN_CONFIRM_REPORTS):
        raise Refused("NOT_ALLOWED")
    feedback.turn_down(feedback_id, who.email or who.name, why)
    return _back(_from_needs_you(back, "/reports"), "turned-down")


@app.get("/labels", response_class=HTMLResponse)
def labels_page(request: Request):
    person(request)
    return page(request, "labels.html", suggestions=data.label_suggestions())


@app.post("/labels/{suggestion_id}")
def decide_label(request: Request, suggestion_id: int, decision: str = Form(""), label: str = Form(""),
                 why: str = Form(""), csrf: str = Form(""), back: str = Form("")):
    who = _check_form(request, csrf)
    if not who.in_group(*CAN_DECIDE_LABELS):
        raise Refused("NOT_ALLOWED")
    if decision not in ("confirmed", "turned_down"):
        raise Refused("CHECK_FAILED", "Choose confirm or turn down.")
    label_helper.decide(suggestion_id, who.email or who.name, decision, label or None, why or None)
    return _back(_from_needs_you(back, "/labels"), decision)


@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request):
    person(request)
    return page(request, "settings.html", settings=data.switch_rows(), changes=data.setting_changes(),
                try_page={"offered": try_it.can_be_offered(), "on": try_it.switched_on()})


@app.post("/settings")
def change_setting(request: Request, agent: str = Form(""), source: str = Form(""), name: str = Form(""),
                   value: str = Form(""), why: str = Form(""), csrf: str = Form("")):
    who = _check_form(request, csrf)
    if not who.in_group(*CAN_CHANGE_SETTINGS):
        raise Refused("NOT_ALLOWED")
    if len(why.strip()) < 3:
        raise Refused("REASON_NEEDED")
    if name not in data.LIMIT_WORDS:
        raise Refused("CHECK_FAILED", "This setting can't be changed here.")
    try:
        number = float(value)
    except ValueError:
        raise Refused("CHECK_FAILED", "Please give a number.") from None
    limits.set_limit(agent, source, name, number, who.email or who.name, why.strip())
    return _back("/settings", "saved")


# --- which agents may ask, and what they may read (section 29) ----------------------------------------
@app.get("/agents", response_class=HTMLResponse)
def agents_page(request: Request):
    person(request)
    return page(request, "agents.html", agents_list=access.listing(), sources=data.source_choices(),
                own=access.SAFE_QUERY_OWN)


@app.post("/agents")
def save_agent(request: Request, agent: str = Form(""), team: str = Form(""), responsible: str = Form(""),
               why: str = Form(""), csrf: str = Form(""), name: str = Form("")):
    access.save_agent(_check_form(request, csrf), agent.strip(), team, responsible, why, name)
    return _back("/agents", "saved")


@app.post("/agents/tables")
def set_agent_tables(request: Request, agent: str = Form(""), source: str = Form(""), tables: list[str] = Form([]),
                     why: str = Form(""), csrf: str = Form("")):
    access.set_tables(_check_form(request, csrf), agent, source, tables, why)
    return _back("/agents", "saved")


@app.post("/agents/remove")
def remove_agent(request: Request, agent: str = Form(""), sure: str = Form(""), why: str = Form(""),
                 csrf: str = Form("")):
    who = _check_form(request, csrf)
    if sure != "yes":
        raise Refused("CHECK_FAILED", "Removing an agent needs \"I am sure\".")
    access.remove_agent(who, agent, why)
    return _back("/agents", "removed")


# --- part 2: switches, approvals and backups --------------------------------------------------------
@app.post("/settings/switch")
def change_switch(request: Request, agent: str = Form(""), source: str = Form(""), name: str = Form(""),
                  value: str = Form(""), why: str = Form(""), sure: str = Form(""), csrf: str = Form("")):
    who = _check_form(request, csrf)
    if name == "take_backup" and value == "off" and sure != "yes":
        raise Refused("CHECK_FAILED", "Switching backups off needs \"I am sure\": changes can't be undone then.")
    switches.set_switch(who, agent, source, name, value, why)
    return _back("/settings", "saved")


@app.get("/approvals", response_class=HTMLResponse)
def approvals_page(request: Request, tab: str = "waiting"):
    me = person(request)
    everyone = me.in_group("managers")  # the manager sees everyone's
    tabs = data.approvals(me.email or me.name, everyone)
    tab = tab if tab in tabs else "waiting"
    return page(request, "approvals.html", tabs=tabs, tab=tab)


@app.get("/approvals/{job_id}", response_class=HTMLResponse)
def approval_page(request: Request, job_id: str):
    me = person(request)
    a = data.approval(job_id)
    if not a:
        raise Refused("UNKNOWN_JOB")
    lists = switches.approver_lists().get(a["approvers_list"], [])
    may = (me.email in lists and me.in_group(a["approvers_list"]) and me.email != a["responsible"]
           and a["status"] == "waiting_for_approval" and not any(d["by_whom"] == me.email for d in a["decided"]))
    return page(request, "approval.html", a=a, may_decide=may)


@app.post("/approvals/{job_id}/approve")
def approve(request: Request, job_id: str, query_hash: str = Form(""), csrf: str = Form("")):
    changes.approve(_check_form(request, csrf), job_id, query_hash)
    return _back(f"/approvals/{job_id}", "approved")


@app.post("/approvals/{job_id}/reject")
def reject(request: Request, job_id: str, query_hash: str = Form(""), why: str = Form(""), csrf: str = Form("")):
    changes.reject(_check_form(request, csrf), job_id, query_hash, why)
    return _back(f"/approvals/{job_id}", "rejected")


@app.get("/backups", response_class=HTMLResponse)
def backups_page(request: Request):
    person(request)
    return page(request, "backups.html", items=data.backup_list())


@app.get("/backups/{backup_id}", response_class=HTMLResponse)
def backup_page(request: Request, backup_id: str):
    person(request)
    return page(request, "backup.html", b=data.backup(backup_id))


@app.post("/backups/{backup_id}/keep")
def keep_backup(request: Request, backup_id: str, why: str = Form(""), csrf: str = Form("")):
    backups.keep_longer(_check_form(request, csrf), backup_id, why)
    return _back(f"/backups/{backup_id}", "kept-longer")


@app.post("/backups/{backup_id}/undo")
def undo_backup(request: Request, backup_id: str, why: str = Form(""), sure: str = Form(""), csrf: str = Form("")):
    who = _check_form(request, csrf)
    if sure != "yes":
        raise Refused("CHECK_FAILED", "Undo needs \"I am sure\".")
    changes.request_undo(who, backup_id, why)
    return _back(f"/backups/{backup_id}", "undo-requested")


from . import dev  # noqa: E402  (the developer view adds its pages to this app)

"""The front door (architecture section 25): MCP for AI agents, and a plain web API
for normal programs. The same checks run behind both; only the way in differs.
"""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from typing import Any

import anyio
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, Field, ValidationError

from . import contract, monitor, service, signin, telemetry
from .contract import AskRequest, GovernedResult
from .reasons import Refused

log = logging.getLogger("safe_query.api")


# --- MCP: the standard way for AI agents to use tools -----------------------------------
mcp = MCPServer("Safe Query", instructions=(
    "Safe Query is the one safe door to the company's databases. Ask in plain words or use a ready-made "
    "template. Always say why. Answers are checked, limited and have private values hidden."))


def _identity(ctx: Context) -> signin.Identity:
    headers = ctx.headers or {}
    return signin.from_header(headers.get("authorization"))


async def _call(fn, *args) -> dict:
    return await anyio.to_thread.run_sync(lambda: fn(*args))


def _as_dict(result: Any) -> dict:
    return result.model_dump() if isinstance(result, BaseModel) else result


async def _ask(ctx: Context, **fields) -> GovernedResult:
    try:
        identity = _identity(ctx)
        req = AskRequest(**{k: v for k, v in fields.items() if v is not None})
    except Refused as no:
        return GovernedResult(status="refused", job_id="-", reason_code=no.code, reason=no.detail)
    except ValidationError as exc:
        return GovernedResult(status="refused", job_id="-", reason_code="BAD_REQUEST",
                              reason=str(exc.errors()[0]["msg"]))
    return await _call(service.ask, identity, req)


@mcp.tool()
async def ask(why: str, ctx: Context, question: str | None = None, template: str | None = None,
              values: dict | None = None, source: str | None = None, tables: list[str] | None = None,
              page: int | None = None) -> GovernedResult:
    """Ask a question in plain words, or run a ready-made template with its values. Say why you ask."""
    return await _ask(ctx, question=question, template=template, values=values or {}, why=why, source=source,
                      tables=tables or [], page=page)


@mcp.tool()
async def list_objects(why: str, ctx: Context, source: str | None = None, object_type: str = "all",
                       page: int = 1) -> GovernedResult:
    """List tables, views, stored procedures and functions, in pages."""
    return await _ask(ctx, template="list_objects", values={"object_type": object_type}, why=why, source=source,
                      page=page)


@mcp.tool()
async def describe_table(table: str, why: str, ctx: Context, source: str | None = None) -> GovernedResult:
    """A table's columns, types, keys, labels and row count."""
    return await _ask(ctx, template="describe_table", values={"table": table}, why=why, source=source)


@mcp.tool()
async def get_definition(object: str, why: str, ctx: Context, source: str | None = None) -> GovernedResult:
    """The DDL of a table or view, or the code of a procedure or function, with secrets hidden."""
    return await _ask(ctx, template="get_definition", values={"object": object}, why=why, source=source)


@mcp.tool()
async def relationships(why: str, ctx: Context, source: str | None = None, table: str | None = None,
                        page: int = 1) -> GovernedResult:
    """Which columns join which tables (foreign keys)."""
    values = {"table": table} if table else {}
    return await _ask(ctx, template="relationships", values=values, why=why, source=source, page=page)


@mcp.tool()
async def column_profile(table: str, column: str, why: str, ctx: Context, source: str | None = None) -> GovernedResult:
    """What a column holds, safely: counts, lengths and patterns; real values only for safe columns."""
    return await _ask(ctx, template="column_profile", values={"table": table, "column": column}, why=why,
                      source=source)


async def _job_action(ctx: Context, fn, *args):
    try:
        identity = _identity(ctx)
    except Refused as no:
        return GovernedResult(status="refused", job_id=args[0], reason_code=no.code, reason=no.detail)
    return await _call(fn, identity, *args)


class ReportReceipt(BaseModel):
    status: str
    job_id: str | None = None
    feedback_id: int | None = None
    reason_code: str | None = None
    reason: str | None = None


@mcp.tool()
async def check(job_id: str, ctx: Context) -> GovernedResult:
    """Is a job still running?"""
    return await _job_action(ctx, service.check, job_id)


@mcp.tool()
async def get_result(job_id: str, ctx: Context) -> GovernedResult:
    """The governed result of a job."""
    return await _job_action(ctx, service.get, job_id)


@mcp.tool()
async def stop(job_id: str, why: str, ctx: Context) -> GovernedResult:
    """Stop your own job."""
    return await _job_action(ctx, service.stop, job_id, why)


@mcp.tool()
async def report(job_id: str, why: str, ctx: Context) -> ReportReceipt:
    """Report that an answer was wrong, and why."""
    out = await _job_action(ctx, service.report, job_id, why)
    return out if isinstance(out, ReportReceipt) else ReportReceipt(**_as_dict(out))



class ReportStatus(BaseModel):
    status: str
    feedback_id: int | None = None
    job_id: str | None = None
    reporter: str | None = None
    reason: str | None = None
    decided_by: str | None = None
    reason_code: str | None = None


@mcp.tool()
async def report_status(feedback_id: int, ctx: Context) -> ReportStatus:
    """Was your report of a wrong answer confirmed or turned down?"""
    try:
        identity = _identity(ctx)
    except Refused as no:
        return ReportStatus(status="refused", reason_code=no.code, reason=no.detail)
    return ReportStatus(**await _call(service.report_status, identity, feedback_id))

LOCAL_HOSTS = ("safe-query", "localhost", "127.0.0.1")


def allowed_hosts() -> list[str]:
    """The names Safe Query answers to over MCP: the local ones and any company address (SAFE_QUERY_PUBLIC_HOSTS)."""
    public = [h.strip() for h in os.environ.get("SAFE_QUERY_PUBLIC_HOSTS", "").split(",") if h.strip()]
    return [name for host in (*LOCAL_HOSTS, *public) for name in (host, f"{host}:*")]


mcp_app = mcp.streamable_http_app(
    streamable_http_path="/",
    json_response=True,
    stateless_http=True,
    transport_security=TransportSecuritySettings(
        allowed_hosts=allowed_hosts(),
        allowed_origins=["http://localhost:8090"]),
    host="0.0.0.0",
)


class RequireSignIn:
    """Nothing reaches the MCP tools without a valid sign-in token (each tool checks it again)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
            try:
                await anyio.to_thread.run_sync(signin.from_header, headers.get("authorization"))
            except Refused as no:
                response = JSONResponse({"reason_code": no.code, "reason": no.detail}, status_code=401)
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


# --- the plain web API, for programs that don't speak MCP --------------------------------
@asynccontextmanager
async def lifespan(app: FastAPI):
    telemetry.setup()
    monitor_stop = monitor.start_loop()  # the Query Monitor, every few minutes
    from . import changes

    changes_stop = changes.start_loop()  # part 2: resumes changes once people decided; backup housekeeping
    from . import label_helper

    labels_stop = label_helper.start_loop()  # suggests labels for new columns, for a person to confirm
    from . import health

    health_stop = health.start_loop()  # is each part up, every minute
    from . import work

    work_stop = work.start_loop()  # long jobs asked for on a screen, such as asking a question again
    try:
        async with mcp.session_manager.run():
            yield
    finally:
        monitor_stop.set()
        changes_stop.set()
        health_stop.set()
        work_stop.set()
        labels_stop.set()


app = FastAPI(title="Safe Query", version=contract.VERSION, lifespan=lifespan,
              description="One safe door between AI agents and the company's databases.")


def caller(authorization: str | None = Header(default=None)) -> signin.Identity:
    try:
        return signin.from_header(authorization)
    except Refused as no:
        raise HTTPException(status_code=401, detail={"reason_code": no.code, "reason": no.detail}) from None


class Why(BaseModel):
    why: str = Field(..., min_length=3, max_length=1000)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/v1/contract")
def get_contract() -> dict:
    return contract.describe()


@app.post("/v1/ask", response_model=GovernedResult)
def http_ask(req: AskRequest, identity: signin.Identity = Depends(caller)) -> GovernedResult:
    return service.ask(identity, req)


@app.get("/v1/jobs/{job_id}", response_model=GovernedResult)
def http_check(job_id: str, identity: signin.Identity = Depends(caller)) -> GovernedResult:
    return service.check(identity, job_id)


@app.get("/v1/jobs/{job_id}/result", response_model=GovernedResult)
def http_get(job_id: str, identity: signin.Identity = Depends(caller)) -> GovernedResult:
    return service.get(identity, job_id)


@app.post("/v1/jobs/{job_id}/stop", response_model=GovernedResult)
def http_stop(job_id: str, body: Why, identity: signin.Identity = Depends(caller)) -> GovernedResult:
    return service.stop(identity, job_id, body.why)


@app.post("/v1/jobs/{job_id}/report")
def http_report(job_id: str, body: Why, identity: signin.Identity = Depends(caller)) -> dict:
    return service.report(identity, job_id, body.why)


@app.get("/v1/reports/{feedback_id}")
def http_report_status(feedback_id: int, identity: signin.Identity = Depends(caller)) -> dict:
    return service.report_status(identity, feedback_id)


@app.exception_handler(Exception)
async def no_details_leak(request: Request, exc: Exception):
    log.exception("unexpected error on %s", request.url.path)
    return JSONResponse({"status": "failed", "reason_code": "INTERNAL_ERROR",
                         "reason": "Something went wrong inside Safe Query. It was recorded."}, status_code=500)


app.mount("/mcp", RequireSignIn(mcp_app))

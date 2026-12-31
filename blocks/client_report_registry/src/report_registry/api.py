"""FastAPI Gateway for Standalone Client Report Registry & Lifecycle Agent (Block 6 — Problem 3.5)."""

from __future__ import annotations

from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from report_registry.config import Settings, get_settings
from report_registry.security import ActorContext, PermissionDeniedError, Role, SecurityBlockedError, assert_safe_text
from report_registry.storage import KillSwitchEngagedError, ReportRegistryDB

MCP_TOOLS = [
    {"name": "list_client_reports", "description": "Single unified catalog of all clients, schedules, formats, channels, and Active/Paused/Disabled status."},
    {"name": "submit_report_change_request", "description": "Request ONBOARD_NEW, MODIFY, PAUSE, RESUME, or DISABLE (strictly gated by human approval)."},
    {"name": "get_report_history", "description": "View full immutable version history for any client report."},
]


class ChangeRequestBody(BaseModel):
    report_id: str = Field(..., min_length=2, max_length=100)
    change_type: str = Field(..., pattern="^(ONBOARD_NEW|MODIFY|PAUSE|RESUME|DISABLE)$")
    reason: str = Field(..., min_length=3, max_length=500)
    proposed_changes: dict[str, Any] = Field(default_factory=dict)


class DecisionRequest(BaseModel):
    decision: str = Field(..., pattern="^(APPROVED|REJECTED)$")
    note: str = Field(default="", max_length=500)


class RollbackRequest(BaseModel):
    target_version: int = Field(..., ge=1)
    reason: str = Field(default="Manager rollback", max_length=400)


class KillSwitchRequest(BaseModel):
    mode: str = Field(..., pattern="^(ACTIVE|KILL_ALL)$")
    reason: str = Field(default="Manual control action", max_length=400)


def resolve_actor(
    x_actor_id: str = Header(default="dev_engineer@example.com"),
    x_actor_role: str = Header(default="ELIGIBLE_DEV"),
) -> ActorContext:
    try:
        role = Role(x_actor_role.upper())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid X-Actor-Role '{x_actor_role}'.") from exc
    return ActorContext(actor_id=x_actor_id, role=role)


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    db = ReportRegistryDB(cfg.state_db_path, cfg.knowledge_base_url)
    app = FastAPI(title=cfg.app_name, version="1.0.0", description="Standalone Block 6 (Use Case 3.5).")

    @app.exception_handler(KillSwitchEngagedError)
    async def _ks(_r: Any, exc: KillSwitchEngagedError) -> JSONResponse:
        return JSONResponse(status_code=503, content={"error": "KILL_SWITCH_ENGAGED", "message": str(exc)})

    @app.exception_handler(PermissionDeniedError)
    async def _pd(_r: Any, exc: PermissionDeniedError) -> JSONResponse:
        return JSONResponse(status_code=403, content={"error": "RBAC_DENIED", "message": str(exc)})

    @app.exception_handler(SecurityBlockedError)
    async def _sb(_r: Any, exc: SecurityBlockedError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"error": "SECURITY_BLOCKED", "message": str(exc)})

    @app.get("/healthz")
    def healthz() -> dict[str, Any]:
        ks = db.get_kill_switch()
        return {"status": "halted" if ks["kill_switch_mode"] == "KILL_ALL" else "healthy", "block": "client_report_registry", "kill_switch_mode": ks["kill_switch_mode"]}

    @app.get("/api/v1/status")
    def status() -> dict[str, Any]:
        reps = db.list_reports()
        return {
            "block": "client_report_registry",
            "use_case_id": "3.5",
            "kill_switch": db.get_kill_switch(),
            "total_reports": len(reps),
            "active_reports": sum(1 for r in reps if r["status"] == "ACTIVE"),
            "paused_reports": sum(1 for r in reps if r["status"] == "PAUSED"),
            "disabled_reports": sum(1 for r in reps if r["status"] == "DISABLED"),
            "pending_approvals": len(db.list_change_requests(status="PENDING")),
        }

    @app.get("/api/v1/mcp/tools")
    def mcp_tools() -> dict[str, Any]:
        db.assert_active()
        return {"protocol": "MCP-1.0", "server_name": "ClientReportRegistryMCP", "tools": MCP_TOOLS}

    @app.get("/api/v1/reports")
    def list_reports(
        client_name: str | None = Query(default=None),
        status_filter: str | None = Query(default=None, alias="status"),
    ) -> dict[str, Any]:
        db.assert_active()
        return {"reports": db.list_reports(client_name=client_name, status=status_filter)}

    @app.get("/api/v1/reports/{report_id}")
    def get_report(report_id: str) -> dict[str, Any]:
        db.assert_active()
        r = db.get_report(report_id)
        if not r:
            raise HTTPException(status_code=404, detail=f"Report '{report_id}' not found.")
        return r

    @app.get("/api/v1/reports/{report_id}/history")
    def get_history(report_id: str) -> dict[str, Any]:
        db.assert_active()
        return {"report_id": report_id, "history": db.get_history(report_id)}

    @app.post("/api/v1/change-requests")
    def submit_change(req: ChangeRequestBody, actor: ActorContext = Depends(resolve_actor)) -> dict[str, Any]:
        assert_safe_text(req.reason)
        assert_safe_text(req.report_id)
        try:
            return db.submit_change_request(req.report_id, req.change_type, req.reason, req.proposed_changes, actor.actor_id, actor.role.value)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/v1/change-requests")
    def list_changes(status_filter: str | None = Query(default=None, alias="status")) -> dict[str, Any]:
        return {"change_requests": db.list_change_requests(status=status_filter)}

    @app.post("/api/v1/change-requests/{request_id}/decision")
    def decide(request_id: str, req: DecisionRequest, actor: ActorContext = Depends(resolve_actor)) -> dict[str, Any]:
        actor.require_minimum_role(Role.ELIGIBLE_DEV, "approve or reject client report lifecycle changes")
        try:
            return db.decide_change_request(request_id, req.decision, actor.actor_id, actor.role.value, req.note)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/v1/reports/{report_id}/rollback")
    def rollback(report_id: str, req: RollbackRequest, actor: ActorContext = Depends(resolve_actor)) -> dict[str, Any]:
        actor.require_minimum_role(Role.MANAGER, "roll back client report configuration")
        try:
            return db.rollback_report(report_id, req.target_version, actor.actor_id, actor.role.value, req.reason)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/v1/kill-switch")
    def get_ks() -> dict[str, Any]:
        return db.get_kill_switch()

    @app.post("/api/v1/kill-switch")
    def set_ks(req: KillSwitchRequest, actor: ActorContext = Depends(resolve_actor)) -> dict[str, Any]:
        actor.require_minimum_role(Role.MANAGER, "operate Kill Switch")
        return db.set_kill_switch(req.mode, actor.actor_id, actor.role.value, req.reason)

    @app.get("/api/v1/audit")
    def audit() -> dict[str, Any]:
        return {"audit_logs": db.list_audit()}

    return app


app = create_app()

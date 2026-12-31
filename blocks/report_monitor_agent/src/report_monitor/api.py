"""FastAPI Gateway for Standalone Missed Report & Pipeline Monitor (Block 5 — Problem 3.4)."""

from __future__ import annotations

from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from report_monitor.config import Settings, get_settings
from report_monitor.engine import ReportMonitorEngine
from report_monitor.security import ActorContext, PermissionDeniedError, Role, SecurityBlockedError
from report_monitor.storage import KillSwitchEngagedError, MonitorStateDB

MCP_TOOLS = [
    {"name": "ingest_pipeline_alert", "description": "Ingest Airflow/Control-M/dbt/Snowflake/FTP alert with storm deduplication & failure-matrix diagnosis."},
    {"name": "list_open_incidents", "description": "List diagnosed report incidents and safe recovery recommendations."},
    {"name": "list_recovery_approvals", "description": "List human approval requests required before any rerun or retransmission."},
]


class AlertRequest(BaseModel):
    report_id: str = Field(..., min_length=1, max_length=100)
    client_name: str = Field(..., min_length=1, max_length=100)
    source_system: str = Field(default="airflow", max_length=60)
    message: str = Field(..., min_length=3, max_length=3000)


class DecisionRequest(BaseModel):
    decision: str = Field(..., pattern="^(APPROVED|REJECTED)$")
    note: str = Field(default="", max_length=500)


class KillSwitchRequest(BaseModel):
    mode: str = Field(..., pattern="^(ACTIVE|KILL_ALL)$")
    reason: str = Field(default="Manual control action", max_length=400)


def resolve_actor(
    x_actor_id: str = Header(default="airflow_monitor_bot"),
    x_actor_role: str = Header(default="ELIGIBLE_DEV"),
) -> ActorContext:
    try:
        role = Role(x_actor_role.upper())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid X-Actor-Role '{x_actor_role}'.") from exc
    return ActorContext(actor_id=x_actor_id, role=role)


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    state_db = MonitorStateDB(cfg.state_db_path, cfg.evidence_dir)
    engine = ReportMonitorEngine(cfg, state_db)

    app = FastAPI(title=cfg.app_name, version="1.0.0", description="Standalone Block 5 (Use Case 3.4).")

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
        ks = state_db.get_kill_switch()
        return {"status": "halted" if ks["kill_switch_mode"] == "KILL_ALL" else "healthy", "block": "report_monitor_agent", "kill_switch_mode": ks["kill_switch_mode"]}

    @app.get("/api/v1/status")
    def status() -> dict[str, Any]:
        return {
            "block": "report_monitor_agent",
            "use_case_id": "3.4",
            "kill_switch": state_db.get_kill_switch(),
            "incidents_count": len(state_db.list_incidents(limit=100)),
            "pending_approvals": len(state_db.list_approvals(status="PENDING")),
            "dedup_window_minutes": cfg.dedup_window_minutes,
        }

    @app.get("/api/v1/mcp/tools")
    def mcp_tools() -> dict[str, Any]:
        state_db.assert_active()
        return {"protocol": "MCP-1.0", "server_name": "ReportMonitorAgentMCP", "tools": MCP_TOOLS}

    @app.post("/api/v1/alerts")
    def ingest_alert(req: AlertRequest, actor: ActorContext = Depends(resolve_actor)) -> dict[str, Any]:
        return engine.ingest_alert(req.report_id, req.client_name, req.source_system, req.message, actor=actor)

    @app.get("/api/v1/incidents")
    def list_incidents(limit: int = Query(default=30, ge=1, le=100)) -> dict[str, Any]:
        return {"incidents": state_db.list_incidents(limit=limit)}

    @app.get("/api/v1/incidents/{inc_id}")
    def get_incident(inc_id: str) -> dict[str, Any]:
        data = state_db.get_incident(inc_id)
        if not data:
            raise HTTPException(status_code=404, detail=f"Incident '{inc_id}' not found.")
        return data

    @app.get("/api/v1/approvals")
    def list_approvals(status_filter: str | None = Query(default=None, alias="status")) -> dict[str, Any]:
        return {"approvals": state_db.list_approvals(status=status_filter)}

    @app.post("/api/v1/approvals/{approval_id}/decision")
    def decide(approval_id: str, req: DecisionRequest, actor: ActorContext = Depends(resolve_actor)) -> dict[str, Any]:
        actor.require_minimum_role(Role.ELIGIBLE_DEV, "approve report reruns or retransmissions")
        try:
            return state_db.decide_approval(approval_id, req.decision, actor.actor_id, actor.role.value, req.note)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/v1/kill-switch")
    def get_ks() -> dict[str, Any]:
        return state_db.get_kill_switch()

    @app.post("/api/v1/kill-switch")
    def set_ks(req: KillSwitchRequest, actor: ActorContext = Depends(resolve_actor)) -> dict[str, Any]:
        actor.require_minimum_role(Role.MANAGER, "operate Kill Switch")
        return state_db.set_kill_switch(req.mode, actor.actor_id, actor.role.value, req.reason)

    @app.get("/api/v1/audit")
    def audit() -> dict[str, Any]:
        return {"audit_logs": state_db.list_audit()}

    return app


app = create_app()

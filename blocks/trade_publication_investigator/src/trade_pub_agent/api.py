"""FastAPI Gateway for Standalone Trade & Account Publication Investigator (Block 4 — Problem 3.3)."""

from __future__ import annotations

from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from trade_pub_agent.adapters import HttpKBContextAdapter, MockInvestigationAdapter
from trade_pub_agent.config import Settings, get_settings
from trade_pub_agent.engine import TradePublicationInvestigator
from trade_pub_agent.security import ActorContext, PermissionDeniedError, Role, SecurityBlockedError
from trade_pub_agent.storage import KillSwitchEngagedError, TradePubStateDB

MCP_TOOLS = [
    {"name": "list_investigation_cases", "description": "List seeded trade/account IDs available for publication investigation."},
    {"name": "investigate_trade_or_account", "description": "Run the 7-step publication playbook and return evidence-backed root cause."},
    {"name": "get_investigation_report", "description": "Retrieve saved investigation report and SHA-256 evidence metadata."},
]


class InvestigateRequest(BaseModel):
    entity_id: str = Field(..., min_length=1, max_length=100)
    draft_escalation: bool = True


class DecisionRequest(BaseModel):
    decision: str = Field(..., pattern="^(APPROVED|REJECTED)$")
    note: str = Field(default="", max_length=500)


class KillSwitchRequest(BaseModel):
    mode: str = Field(..., pattern="^(ACTIVE|KILL_ALL)$")
    reason: str = Field(default="Manual control action", max_length=400)


def resolve_actor(
    x_actor_id: str = Header(default="support_eng@example.com"),
    x_actor_role: str = Header(default="ELIGIBLE_DEV"),
) -> ActorContext:
    try:
        role = Role(x_actor_role.upper())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid X-Actor-Role '{x_actor_role}'.") from exc
    return ActorContext(actor_id=x_actor_id, role=role)


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    state_db = TradePubStateDB(cfg.state_db_path, cfg.evidence_dir)
    data_port = MockInvestigationAdapter()
    kb_port = HttpKBContextAdapter(cfg)
    investigator = TradePublicationInvestigator(state_db, data_port, kb_port)

    app = FastAPI(title=cfg.app_name, version="1.0.0", description="Standalone Block 4 (Use Case 3.3).")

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
        return {"status": "halted" if ks["kill_switch_mode"] == "KILL_ALL" else "healthy", "block": "trade_publication_investigator", "kill_switch_mode": ks["kill_switch_mode"]}

    @app.get("/api/v1/status")
    def status() -> dict[str, Any]:
        return {
            "block": "trade_publication_investigator",
            "use_case_id": "3.3",
            "kill_switch": state_db.get_kill_switch(),
            "cases_available": len(data_port.list_cases()),
            "recent_investigations": len(state_db.list_investigations(limit=50)),
            "pending_approvals": len(state_db.list_approvals(status="PENDING")),
            "knowledge_base_url": cfg.knowledge_base_url,
        }

    @app.get("/api/v1/mcp/tools")
    def mcp_tools() -> dict[str, Any]:
        state_db.assert_active()
        return {"protocol": "MCP-1.0", "server_name": "TradePublicationInvestigatorMCP", "tools": MCP_TOOLS}

    @app.get("/api/v1/cases")
    def list_cases() -> dict[str, Any]:
        state_db.assert_active()
        return {"cases": data_port.list_cases()}

    @app.post("/api/v1/investigate")
    def investigate(req: InvestigateRequest, actor: ActorContext = Depends(resolve_actor)) -> dict[str, Any]:
        return investigator.investigate(req.entity_id, actor=actor, draft_escalation=req.draft_escalation)

    @app.get("/api/v1/investigations")
    def list_investigations(limit: int = Query(default=25, ge=1, le=100)) -> dict[str, Any]:
        return {"investigations": state_db.list_investigations(limit=limit)}

    @app.get("/api/v1/investigations/{inv_id}")
    def get_investigation(inv_id: str) -> dict[str, Any]:
        data = state_db.get_investigation(inv_id)
        if not data:
            raise HTTPException(status_code=404, detail=f"Investigation '{inv_id}' not found.")
        return data

    @app.get("/api/v1/approvals")
    def list_approvals(status_filter: str | None = Query(default=None, alias="status")) -> dict[str, Any]:
        return {"approvals": state_db.list_approvals(status=status_filter)}

    @app.post("/api/v1/approvals/{approval_id}/decision")
    def decide(approval_id: str, req: DecisionRequest, actor: ActorContext = Depends(resolve_actor)) -> dict[str, Any]:
        actor.require_minimum_role(Role.ELIGIBLE_DEV, "approve escalation tickets")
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

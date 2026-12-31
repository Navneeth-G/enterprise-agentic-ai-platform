"""FastAPI Gateway & Single-Pane Web UI for Enterprise Unified Orchestrator (Block 7)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from unified_orchestrator.config import Settings, get_settings
from unified_orchestrator.service import UnifiedOrchestratorService

WEB_DIR = Path(__file__).parent / "web"


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=3000)
    session_id: str = Field(default="unified_portal", max_length=100)


class ApprovalDecisionRequest(BaseModel):
    block: str = Field(..., pattern="^(recon|trade_pub|report_monitor|report_registry|kb)$")
    item_id: str = Field(..., min_length=1, max_length=120)
    decision: str = Field(..., pattern="^(APPROVED|REJECTED)$")
    note: str = Field(default="Approved from Unified DataPlatform Portal", max_length=400)


class KillSwitchRequest(BaseModel):
    mode: str = Field(..., pattern="^(ACTIVE|KILL_ALL)$")
    reason: str = Field(default="Manager global control action", max_length=400)


def resolve_actor(
    x_actor_id: str = Header(default="dev_alex@example.com"),
    x_actor_role: str = Header(default="ELIGIBLE_DEV"),
) -> tuple[str, str]:
    return x_actor_id, x_actor_role.upper()


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    svc = UnifiedOrchestratorService(cfg)
    app = FastAPI(title=cfg.app_name, version="1.0.0")
    app.state.svc = svc

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html")

    @app.get("/healthz")
    def healthz() -> dict[str, Any]:
        return {"status": "halted" if svc.kill_switch_mode == "KILL_ALL" else "healthy", "block": "unified_orchestrator", "kill_switch_mode": svc.kill_switch_mode}

    @app.get("/api/v1/blocks")
    def list_blocks() -> dict[str, Any]:
        return {"blocks": svc.check_all_health(), "global_kill_switch": svc.kill_switch_mode}

    @app.post("/api/v1/chat")
    def chat(req: ChatRequest, actor: tuple[str, str] = Depends(resolve_actor)) -> dict[str, Any]:
        return svc.route_chat(req.message, actor_id=actor[0], actor_role=actor[1], session_id=req.session_id)

    @app.get("/api/v1/waiting-for-you")
    def waiting() -> dict[str, Any]:
        return svc.collect_waiting_for_you()

    @app.post("/api/v1/waiting-for-you/decide")
    def decide(req: ApprovalDecisionRequest, actor: tuple[str, str] = Depends(resolve_actor)) -> dict[str, Any]:
        if actor[1] not in {"ELIGIBLE_DEV", "MANAGER"}:
            raise HTTPException(status_code=403, detail="Requires ELIGIBLE_DEV or MANAGER role.")
        return svc.decide_waiting_item(req.block, req.item_id, req.decision, req.note, actor[0], actor[1])

    @app.post("/api/v1/kill-switch")
    def kill_switch(req: KillSwitchRequest, actor: tuple[str, str] = Depends(resolve_actor)) -> dict[str, Any]:
        if actor[1] != "MANAGER":
            raise HTTPException(status_code=403, detail="Only MANAGER can operate the Global Kill Switch.")
        return svc.broadcast_kill_switch(req.mode, req.reason, actor[0], actor[1])

    return app


app = create_app()

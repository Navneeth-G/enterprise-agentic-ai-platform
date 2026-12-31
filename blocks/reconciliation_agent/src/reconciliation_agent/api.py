"""FastAPI Gateway for Standalone Cross-DB Reconciliation Agent (Block 3 — Problem 3.2)."""

from __future__ import annotations

from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from reconciliation_agent.adapters import HttpKnowledgeContextAdapter, HybridDataComparisonAdapter
from reconciliation_agent.config import Settings, get_settings
from reconciliation_agent.engine import ReconciliationEngine
from reconciliation_agent.llm import UnifiedLLMClient
from reconciliation_agent.security import (
    ActorContext,
    PermissionDeniedError,
    Role,
    SecurityBlockedError,
)
from reconciliation_agent.storage import KillSwitchEngagedError, ReconciliationStateDB

MCP_TOOLS = [
    {"name": "list_parity_datasets", "description": "List available cross-DB datasets (Snowflake vs Oracle/SQL Server)."},
    {"name": "run_cross_db_reconciliation", "description": "Run read-only parity check (counts, totals, keys, column diff, root-cause classification)."},
    {"name": "get_reconciliation_run", "description": "Retrieve full reconciliation result and SHA-256 evidence pack."},
    {"name": "list_reconciliation_approvals", "description": "List human review tickets drafted for parity mismatches."},
]


class ReconcileRequest(BaseModel):
    dataset_id: str = Field(..., min_length=1, max_length=120)
    create_fix_approval: bool = True


class DecisionRequest(BaseModel):
    decision: str = Field(..., pattern="^(APPROVED|REJECTED)$")
    note: str = Field(default="", max_length=500)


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
    state_db = ReconciliationStateDB(cfg.state_db_path, cfg.evidence_dir)
    data_port = HybridDataComparisonAdapter(cfg)
    kb_port = HttpKnowledgeContextAdapter(cfg)
    llm_port = UnifiedLLMClient(cfg)
    engine = ReconciliationEngine(cfg, state_db, data_port, kb_port, llm_port)

    app = FastAPI(
        title=cfg.app_name,
        version="1.0.0",
        description="Standalone Block 3 (Use Case 3.2): Cross-DB parity & mismatch root-cause agent.",
    )
    app.state.engine = engine
    app.state.state_db = state_db

    @app.exception_handler(KillSwitchEngagedError)
    async def _ks(_req: Any, exc: KillSwitchEngagedError) -> JSONResponse:
        return JSONResponse(status_code=503, content={"error": "KILL_SWITCH_ENGAGED", "message": str(exc)})

    @app.exception_handler(PermissionDeniedError)
    async def _pd(_req: Any, exc: PermissionDeniedError) -> JSONResponse:
        return JSONResponse(status_code=403, content={"error": "RBAC_DENIED", "message": str(exc)})

    @app.exception_handler(SecurityBlockedError)
    async def _sb(_req: Any, exc: SecurityBlockedError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"error": "SECURITY_BLOCKED", "message": str(exc)})

    @app.get("/healthz")
    def healthz() -> dict[str, Any]:
        ks = state_db.get_kill_switch()
        return {"status": "halted" if ks["kill_switch_mode"] == "KILL_ALL" else "healthy", "block": "reconciliation_agent", "kill_switch_mode": ks["kill_switch_mode"]}

    @app.get("/api/v1/status")
    def status() -> dict[str, Any]:
        return {
            "block": "reconciliation_agent",
            "use_case_id": "3.2",
            "kill_switch": state_db.get_kill_switch(),
            "datasets_count": len(data_port.list_datasets()),
            "recent_runs": len(state_db.list_runs(limit=50)),
            "pending_approvals": len(state_db.list_approvals(status="PENDING")),
            "llm_health": llm_port.health(),
            "knowledge_base_url": cfg.knowledge_base_url,
            "safe_query_url": cfg.safe_query_url,
        }

    @app.get("/api/v1/mcp/tools")
    def mcp_tools() -> dict[str, Any]:
        state_db.assert_active()
        return {"protocol": "MCP-1.0", "server_name": "EnterpriseReconciliationAgent", "tools": MCP_TOOLS}

    @app.get("/api/v1/datasets")
    def list_datasets() -> dict[str, Any]:
        state_db.assert_active()
        return {"datasets": data_port.list_datasets()}

    @app.post("/api/v1/reconcile")
    def reconcile(req: ReconcileRequest, actor: ActorContext = Depends(resolve_actor)) -> dict[str, Any]:
        return engine.run_reconciliation(req.dataset_id, actor=actor, create_fix_approval=req.create_fix_approval)

    @app.get("/api/v1/runs")
    def list_runs(limit: int = Query(default=25, ge=1, le=100)) -> dict[str, Any]:
        return {"runs": state_db.list_runs(limit=limit)}

    @app.get("/api/v1/runs/{run_id}")
    def get_run(run_id: str) -> dict[str, Any]:
        data = state_db.get_run(run_id)
        if not data:
            raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found.")
        return data

    @app.get("/api/v1/approvals")
    def list_approvals(status_filter: str | None = Query(default=None, alias="status")) -> dict[str, Any]:
        return {"approvals": state_db.list_approvals(status=status_filter)}

    @app.post("/api/v1/approvals/{approval_id}/decision")
    def decide_approval(approval_id: str, req: DecisionRequest, actor: ActorContext = Depends(resolve_actor)) -> dict[str, Any]:
        actor.require_minimum_role(Role.ELIGIBLE_DEV, "approve or reject reconciliation fix proposals")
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

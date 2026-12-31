"""Production FastAPI Gateway serving Downstream Agents, Developer Chat & Manager Command Center."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from agentic_kb.container import PlatformContainer, get_container
from agentic_kb.interfaces.mcp_server import MCP_TOOL_CATALOG
from agentic_kb.security.rbac import ActorContext, PermissionDeniedError, Role
from agentic_kb.storage.state_db import KillSwitchEngagedError

WEB_DIR = Path(__file__).parent / "web"


# ------------------------------------------------------------------
# Request Schemas (Pydantic Strict Validation)
# ------------------------------------------------------------------
class TermRequest(BaseModel):
    term: str = Field(..., min_length=1, max_length=200)
    session_id: str | None = None


class AssetDiscoveryRequest(BaseModel):
    intent: str = Field(..., min_length=1, max_length=1000)
    db_filter: str | None = None
    top_k: int = Field(default=5, ge=1, le=15)


class LineageRequest(BaseModel):
    asset_name_or_id: str = Field(..., min_length=1, max_length=300)
    hops: int = Field(default=2, ge=1, le=4)


class SQLValidateRequest(BaseModel):
    sql_query: str = Field(..., min_length=1, max_length=15000)
    dialect: str = Field(default="snowflake")


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    session_id: str = Field(default="dev_session_01", min_length=1, max_length=120)


class DeveloperClaimRequest(BaseModel):
    entity_id: str = Field(..., min_length=2, max_length=300)
    claim_value: str = Field(..., min_length=3, max_length=3000)
    attribute_name: str = Field(default="business_meaning")
    entity_type: str = Field(default="business_term")
    canonical_name: str | None = None
    database_platform: str = Field(default="domain")
    recompile_candidate: bool = True


class ManagerLockRequest(BaseModel):
    entity_id: str = Field(..., min_length=2, max_length=300)
    canonical_value: str = Field(..., min_length=3, max_length=3000)
    attribute_name: str = Field(default="business_meaning")
    recompile_and_promote: bool = True


class KillSwitchRequest(BaseModel):
    mode: str = Field(..., pattern="^(ACTIVE|FREEZE_BUILD|KILL_ALL)$")
    reason: str = Field(default="Manager manual control action", max_length=500)


class DAGTriggerRequest(BaseModel):
    force_full_rebuild: bool = False
    promote_to_production: bool = False
    trigger_source: str = "manual_ui_trigger"


class VersionPromoteRequest(BaseModel):
    target_version: str = Field(..., min_length=2, max_length=30)


class RawFileUploadRequest(BaseModel):
    filename: str = Field(..., pattern=r"^[a-zA-Z0-9_\-\.]+\.(md|sql|py|txt|yaml)$")
    content: str = Field(..., min_length=5, max_length=100000)
    auto_trigger_dag: bool = True


# ------------------------------------------------------------------
# App Factory & Security Dependencies
# ------------------------------------------------------------------
def resolve_actor(
    x_actor_id: str = Header(default="dev_alex@example.com"),
    x_actor_role: str = Header(default="ELIGIBLE_DEV"),
) -> ActorContext:
    try:
        role = Role(x_actor_role.upper())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid X-Actor-Role '{x_actor_role}'.") from exc
    return ActorContext(actor_id=x_actor_id, role=role)


def create_app(container: PlatformContainer | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        c: PlatformContainer = app.state.container
        c.bootstrap_if_empty()
        yield

    app = FastAPI(
        title="Agentic Enterprise Knowledge Base & Context Platform",
        version="1.0.0",
        description="Pre-SQL Context Engineering, Cross-DB Lineage, Multi-Dev Claim Arbitration & Manager DAG Control Plane.",
        lifespan=lifespan,
    )
    app.state.container = container or get_container()

    def get_c() -> PlatformContainer:
        return app.state.container

    @app.exception_handler(KillSwitchEngagedError)
    async def handle_kill_switch(_req: Any, exc: KillSwitchEngagedError) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={
                "error": "SERVICE_HALTED_BY_KILL_SWITCH",
                "kill_switch_mode": exc.mode,
                "message": str(exc),
            },
        )

    @app.exception_handler(PermissionDeniedError)
    async def handle_perm_denied(_req: Any, exc: PermissionDeniedError) -> JSONResponse:
        return JSONResponse(
            status_code=403,
            content={"error": "RBAC_PERMISSION_DENIED", "message": str(exc)},
        )

    # ---------------- UI & Health ----------------
    @app.get("/", include_in_schema=False)
    def serve_portal() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html")

    @app.get("/healthz")
    def healthz(c: PlatformContainer = Depends(get_c)) -> dict[str, Any]:
        ks = c.state_db.get_kill_switch()
        reg = c.blob_store.get_registry()
        return {
            "status": "halted" if ks["kill_switch_mode"] == "KILL_ALL" else "healthy",
            "kill_switch_mode": ks["kill_switch_mode"],
            "active_production_version": reg.get("production_version"),
        }

    @app.get("/api/v1/status")
    def platform_status(c: PlatformContainer = Depends(get_c)) -> dict[str, Any]:
        reg = c.blob_store.get_registry()
        prod_manifest = c.blob_store.get_snapshot_manifest(reg.get("production_version"))
        return {
            "app_name": c.settings.app_name,
            "kill_switch": c.state_db.get_kill_switch(),
            "registry": reg,
            "active_production_manifest": prod_manifest,
            "query_cache_stats": c.query_agent.query_cache.stats(),
            "llm_health": c.llm_client.check_live_llm_health(),
            "eligible_developers": c.settings.eligible_developers,
            "manager_email": c.settings.manager_email,
            "open_dev_tickets": len(c.state_db.list_tickets(status="OPEN", assigned_role="ELIGIBLE_DEV")),
            "open_manager_conflicts": len(c.state_db.list_tickets(status="OPEN", assigned_role="MANAGER")),
            "latest_dag_run": c.state_db.get_dag_run(),
        }

    # ---------------- Downstream Agent Pre-SQL Context & MCP Endpoints ----------------
    @app.get("/api/v1/mcp/tools")
    def list_mcp_tools(c: PlatformContainer = Depends(get_c)) -> dict[str, Any]:
        c.state_db.assert_serving_allowed()
        return {"protocol": "MCP-1.0", "server_name": "AgenticEnterpriseKnowledgeBase", "tools": MCP_TOOL_CATALOG}

    @app.post("/api/v1/context/resolve-term")
    def api_resolve_term(req: TermRequest, c: PlatformContainer = Depends(get_c)) -> dict[str, Any]:
        return c.query_agent.resolve_business_term(req.term, session_id=req.session_id)

    @app.post("/api/v1/context/discover-assets")
    def api_discover_assets(req: AssetDiscoveryRequest, c: PlatformContainer = Depends(get_c)) -> dict[str, Any]:
        return c.query_agent.discover_relevant_assets(
            req.intent, db_filter=req.db_filter or None, top_k=req.top_k
        )

    @app.get("/api/v1/context/table/{asset_name:path}")
    def api_table_context(asset_name: str, c: PlatformContainer = Depends(get_c)) -> dict[str, Any]:
        return c.query_agent.get_table_deep_context(asset_name)

    @app.post("/api/v1/context/lineage")
    def api_lineage(req: LineageRequest, c: PlatformContainer = Depends(get_c)) -> dict[str, Any]:
        return c.query_agent.get_lineage_subgraph(req.asset_name_or_id, hops=req.hops)

    @app.post("/api/v1/context/validate-sql")
    def api_validate_sql(req: SQLValidateRequest, c: PlatformContainer = Depends(get_c)) -> dict[str, Any]:
        return c.query_agent.validate_and_explain_sql(req.sql_query, dialect=req.dialect)

    @app.get("/api/v1/catalog/export/{source}")
    def api_export_source_catalog(source: str, c: PlatformContainer = Depends(get_c)) -> dict[str, Any]:
        """Universal Open Catalog Contract consumed by Safe Query or any other team's SQL agent."""
        return c.query_agent.export_source_catalog(source)

    # ---------------- Developer Chat, Tickets & Tribal Contribution ----------------
    @app.post("/api/v1/chat")
    def api_chat(
        req: ChatRequest,
        actor: ActorContext = Depends(resolve_actor),
        c: PlatformContainer = Depends(get_c),
    ) -> dict[str, Any]:
        return c.query_agent.chat(
            message=req.message, session_id=req.session_id, actor_id=actor.actor_id
        )

    @app.get("/api/v1/tickets")
    def api_list_tickets(
        status: str | None = Query(default=None),
        assigned_role: str | None = Query(default=None),
        c: PlatformContainer = Depends(get_c),
    ) -> dict[str, Any]:
        c.state_db.assert_serving_allowed()
        return {"tickets": c.state_db.list_tickets(status=status, assigned_role=assigned_role)}

    @app.post("/api/v1/claims/developer")
    def api_submit_dev_claim(
        req: DeveloperClaimRequest,
        actor: ActorContext = Depends(resolve_actor),
        c: PlatformContainer = Depends(get_c),
    ) -> dict[str, Any]:
        try:
            res = c.arbiter.submit_developer_claim(
                actor=actor,
                entity_id=req.entity_id,
                claim_value=req.claim_value,
                attribute_name=req.attribute_name,
                entity_type=req.entity_type,
                canonical_name=req.canonical_name,
                database_platform=req.database_platform,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        # Compile experimental vNext snapshot if requested (keeps current Production version isolated!)
        if req.recompile_candidate:
            ks = c.state_db.get_kill_switch()
            if ks["kill_switch_mode"] == "ACTIVE":
                dag_run = c.compiler_dag.execute_pipeline(
                    triggered_by=actor.actor_id,
                    trigger_source=f"developer_claim:{req.entity_id}",
                    promote_to_production=False,
                )
                res["candidate_dag_run"] = {
                    "run_id": dag_run.get("run_id"),
                    "produced_version": dag_run.get("produced_version"),
                }
        return res

    @app.post("/api/v1/raw-files")
    def api_upload_raw_file(
        req: RawFileUploadRequest,
        actor: ActorContext = Depends(resolve_actor),
        c: PlatformContainer = Depends(get_c),
    ) -> dict[str, Any]:
        c.state_db.assert_build_allowed()
        actor.require_minimum_role(Role.ELIGIBLE_DEV, "add raw project artifact")
        target = (c.settings.raw_files_dir / req.filename).resolve()
        if c.settings.raw_files_dir.resolve() not in target.parents:
            raise HTTPException(status_code=400, detail="Invalid filename path traversal.")
        target.write_text(req.content, encoding="utf-8")
        c.state_db.record_audit(
            actor.actor_id, actor.role.value, "RAW_FILE_ADDED", req.filename, {"bytes": len(req.content)}
        )
        dag_run = None
        if req.auto_trigger_dag:
            dag_run = c.compiler_dag.execute_pipeline(
                triggered_by=actor.actor_id,
                trigger_source=f"new_raw_file:{req.filename}",
                promote_to_production=False,
            )
        return {"saved_file": req.filename, "dag_run": dag_run}

    # ---------------- Manager Command Center (DAG, Kill Switch, Truth Lock, Versions) ----------------
    @app.get("/api/v1/dag/runs")
    def api_list_dag_runs(c: PlatformContainer = Depends(get_c)) -> dict[str, Any]:
        return {"latest": c.state_db.get_dag_run(), "history": c.state_db.list_dag_runs(limit=10)}

    @app.post("/api/v1/dag/trigger")
    def api_trigger_dag(
        req: DAGTriggerRequest,
        actor: ActorContext = Depends(resolve_actor),
        c: PlatformContainer = Depends(get_c),
    ) -> dict[str, Any]:
        actor.require_minimum_role(Role.ELIGIBLE_DEV, "trigger Knowledge Compiler DAG")
        if req.promote_to_production:
            actor.require_minimum_role(Role.MANAGER, "directly promote DAG output to Production")
        run = c.compiler_dag.execute_pipeline(
            triggered_by=actor.actor_id,
            trigger_source=req.trigger_source,
            force_full_rebuild=req.force_full_rebuild,
            promote_to_production=req.promote_to_production,
        )
        return run

    @app.get("/api/v1/kill-switch")
    def api_get_kill_switch(c: PlatformContainer = Depends(get_c)) -> dict[str, Any]:
        return c.state_db.get_kill_switch()

    @app.post("/api/v1/kill-switch")
    def api_set_kill_switch(
        req: KillSwitchRequest,
        actor: ActorContext = Depends(resolve_actor),
        c: PlatformContainer = Depends(get_c),
    ) -> dict[str, Any]:
        actor.require_minimum_role(Role.MANAGER, "operate Global Emergency Kill Switch")
        return c.state_db.set_kill_switch(
            mode=req.mode, actor_id=actor.actor_id, actor_role=actor.role.value, reason=req.reason
        )

    @app.post("/api/v1/governance/manager-lock")
    def api_manager_lock(
        req: ManagerLockRequest,
        actor: ActorContext = Depends(resolve_actor),
        c: PlatformContainer = Depends(get_c),
    ) -> dict[str, Any]:
        try:
            res = c.arbiter.apply_manager_canonical_lock(
                actor=actor,
                entity_id=req.entity_id,
                canonical_value=req.canonical_value,
                attribute_name=req.attribute_name,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if req.recompile_and_promote:
            ks = c.state_db.get_kill_switch()
            if ks["kill_switch_mode"] == "ACTIVE":
                dag_run = c.compiler_dag.execute_pipeline(
                    triggered_by=actor.actor_id,
                    trigger_source=f"manager_canonical_lock:{req.entity_id}",
                    promote_to_production=True,
                )
                res["promoted_dag_run"] = {
                    "run_id": dag_run.get("run_id"),
                    "production_version": dag_run.get("produced_version"),
                }
        return res

    @app.get("/api/v1/versions")
    def api_list_versions(c: PlatformContainer = Depends(get_c)) -> dict[str, Any]:
        return c.blob_store.get_registry()

    @app.post("/api/v1/versions/promote-or-rollback")
    def api_promote_or_rollback(
        req: VersionPromoteRequest,
        actor: ActorContext = Depends(resolve_actor),
        c: PlatformContainer = Depends(get_c),
    ) -> dict[str, Any]:
        c.state_db.assert_serving_allowed()
        actor.require_minimum_role(Role.MANAGER, "promote or roll back Production KB version")
        try:
            reg = c.blob_store.promote_or_rollback_version(req.target_version, actor.actor_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        c.state_db.record_audit(
            actor.actor_id,
            actor.role.value,
            "PROMOTE_OR_ROLLBACK_SNAPSHOT",
            req.target_version,
            {"active_production_version": reg["production_version"]},
        )
        return reg

    @app.get("/api/v1/entities")
    def api_list_entities(
        entity_type: str | None = Query(default=None),
        status: str | None = Query(default=None),
        c: PlatformContainer = Depends(get_c),
    ) -> dict[str, Any]:
        c.state_db.assert_serving_allowed()
        return {"entities": c.state_db.list_entities(entity_type=entity_type, status=status)}

    @app.get("/api/v1/notifications")
    def api_list_notifications(
        recipient: str | None = Query(default=None),
        c: PlatformContainer = Depends(get_c),
    ) -> dict[str, Any]:
        return {"notifications": c.state_db.list_notifications(recipient=recipient)}

    @app.get("/api/v1/audit")
    def api_list_audit(c: PlatformContainer = Depends(get_c)) -> dict[str, Any]:
        return {"audit_logs": c.state_db.list_audit_logs(limit=60)}

    return app


app = create_app()

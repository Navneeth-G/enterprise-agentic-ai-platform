"""Downstream Pre-SQL Context Discovery & Interactive Zero-Hallucination Chat Agent.

Powers:
1. All 5 MCP / REST Downstream Agent Pre-SQL Discovery tools:
   - resolve_business_term
   - discover_relevant_assets
   - get_table_deep_context
   - get_lineage_subgraph
   - validate_and_explain_sql
2. Developer Chat Interface with:
   - Bounded Loop Engineering trace (Plan -> Retrieve -> Lineage Expand -> Epistemic Critique -> Synthesize)
   - Token-Budgeted Context Engineering & live Token Savings %
   - Strict 0%-Confidence Abstention ("I don't know — tell me temporarily if you know")
   - Ephemeral Session-Scoped Teaching (10%-30% confidence, physically isolated from Production KB)
"""

from __future__ import annotations

import re
from typing import Any

from agentic_kb.agents.context_engineer import ContextEngineer
from agentic_kb.agents.loop_engine import AgenticLoopRunner
from agentic_kb.agents.tool_registry import AgentToolRegistry
from agentic_kb.config import Settings
from agentic_kb.llm.provider import UnifiedLLMClient
from agentic_kb.plugins.sql_lineage import SQLLineageParser
from agentic_kb.security.guardrails import SecurityGuardrails
from agentic_kb.storage.blob_store import BlobSnapshotStore
from agentic_kb.storage.query_cache import VersionedQueryCache
from agentic_kb.storage.state_db import StateDB


class KnowledgeQueryAgent:
    """Zero-hallucination context discovery agent serving downstream MCP agents and human developers."""

    TEMP_TEACH_RE = re.compile(
        r"^(?:temp(?:orary|orarily)?\s*[:\-]?\s*|for\s+this\s+session\s*[:\-]?\s*)([A-Za-z0-9_.\-]+)\s+(?:means|is|stands\s+for|=)\s+(.+)$",
        re.IGNORECASE,
    )
    OUT_OF_SCOPE_PERSONAL_RE = re.compile(
        r"^\s*(?:hi|hello|hey|who\s+am\s+i|what\s+is\s+my\s+name|tell\s+me\s+a\s+joke|what\s+is\s+the\s+weather.*)\s*\??\s*$",
        re.IGNORECASE,
    )

    def __init__(
        self,
        settings: Settings,
        state_db: StateDB,
        blob_store: BlobSnapshotStore,
        llm_client: UnifiedLLMClient,
    ):
        self.settings = settings
        self.state_db = state_db
        self.blob_store = blob_store
        self.llm_client = llm_client
        self.context_engineer = ContextEngineer(settings.default_context_token_budget)
        self.query_cache = VersionedQueryCache(max_entries=2048, ttl_seconds=3600)
        self.tool_registry = AgentToolRegistry()
        self._register_default_tools()

    def _active_version(self) -> str | None:
        return self.blob_store.get_registry().get("production_version")

    def _session_fingerprint(self, session_id: str | None) -> str:
        if not session_id:
            return ""
        hints = self.state_db.get_ephemeral_session_hints(session_id)
        if not hints:
            return ""
        return "|".join(f"{h['key_term']}={h['temp_meaning']}" for h in hints)

    def _register_default_tools(self) -> None:
        """Register all agent tools into the hot-swappable AgentToolRegistry."""
        self.tool_registry.register(
            name="search_snapshot_cards",
            description="Hybrid BM25 + Cosine Vector search across verified Production Knowledge Cards.",
            handler=lambda query, top_k=5, db_filter=None, entity_type=None: self.blob_store.search_snapshot(
                query, top_k=top_k, db_filter=db_filter, entity_type=entity_type
            ),
        )
        self.tool_registry.register(
            name="traverse_graph_lineage",
            description="Multi-hop cross-database lineage traversal across SQL Server, Oracle, and Snowflake.",
            handler=lambda asset_query, max_hops=2: self.blob_store.traverse_lineage_subgraph(
                asset_query, max_hops=max_hops
            ),
        )
        self.tool_registry.register(
            name="analyze_sql_ast",
            description="Static multi-dialect SQL AST parser and safety checker.",
            handler=lambda sql_text, dialect="snowflake": SQLLineageParser.analyze_sql(
                sql_text, dialect=dialect
            ),
        )

    # ------------------------------------------------------------------
    # 5 Downstream Agent MCP / REST Pre-SQL Discovery Tools
    # ------------------------------------------------------------------
    def resolve_business_term(self, term: str, session_id: str | None = None) -> dict[str, Any]:
        self.state_db.assert_serving_allowed()
        guard = SecurityGuardrails.inspect_and_sandbox(term, source_label="mcp:resolve_business_term")
        if not guard.is_safe:
            return {"status": "BLOCKED_PROMPT_INJECTION", "threats": guard.threats_detected, "confidence": 0.0}

        clean_term = guard.sanitized_text.strip()
        cache_key = VersionedQueryCache.build_key(
            self._active_version(), "resolve_term", clean_term, self._session_fingerprint(session_id)
        )
        cached = self.query_cache.get(cache_key)
        if cached is not None:
            return cached

        snap = self.blob_store.search_snapshot(clean_term, top_k=3, entity_type="business_term")
        exact = next(
            (
                r
                for r in snap["results"]
                if r["canonical_name"].lower() == clean_term.lower()
                or r["entity_id"].lower() == f"term:{clean_term.lower()}"
            ),
            None,
        )

        # Check ephemeral session scratchpad if missing or UNKNOWN
        session_match = None
        if session_id:
            for h in self.state_db.get_ephemeral_session_hints(session_id):
                if h["key_term"].lower() == clean_term.lower():
                    session_match = h
                    break

        if exact and exact["status"] != "UNKNOWN" and exact["active_summary"]:
            res = {
                "status": exact["status"],
                "term": exact["canonical_name"],
                "entity_id": exact["entity_id"],
                "definition": exact["active_summary"],
                "confidence": exact["confidence"],
                "locked_by_manager": exact["locked_by_manager"],
                "snapshot_version": snap["version"],
                "claims_history": exact["claims"][:4],
            }
            self.query_cache.set(cache_key, res)
            return res

        if session_match:
            res = {
                "status": "TEMPORARY_SESSION_HINT",
                "term": clean_term,
                "definition": session_match["temp_meaning"],
                "confidence": session_match["confidence"],
                "warning": "Unverified session-only definition (20% confidence). Excluded from Production KB.",
            }
            self.query_cache.set(cache_key, res)
            return res

        # Strict Zero-Hallucination Abstention!
        res = {
            "status": "UNKNOWN",
            "term": clean_term,
            "definition": None,
            "confidence": 0.0,
            "snapshot_version": snap["version"],
            "abstain_message": (
                f"I don't know what '{clean_term}' means — it is not verified in Production KB "
                f"({snap['version'] or 'none'}). If you know, tell me for temporary session use (10%-30% confidence), "
                f"or ask an Eligible Developer to submit it for permanent KB review."
            ),
        }
        self.query_cache.set(cache_key, res, raw_query_text=guard.sanitized_text)
        return res

    def discover_relevant_assets(
        self, intent_or_topic: str, db_filter: str | None = None, top_k: int = 5
    ) -> dict[str, Any]:
        """Answers: 'Where should I look for trades?' / 'What tables are related to margin watermarks?'"""
        self.state_db.assert_serving_allowed()
        guard = SecurityGuardrails.inspect_and_sandbox(intent_or_topic, source_label="mcp:discover_assets")
        if not guard.is_safe:
            return {"status": "BLOCKED_PROMPT_INJECTION", "threats": guard.threats_detected}

        cache_key = VersionedQueryCache.build_key(
            self._active_version(),
            "discover_assets",
            {"intent": guard.sanitized_text, "db": db_filter, "k": top_k},
        )
        cached = self.query_cache.get(cache_key, raw_query_text=guard.sanitized_text)
        if cached is not None:
            return cached

        snap = self.blob_store.search_snapshot(guard.sanitized_text, top_k=top_k + 3, db_filter=db_filter)
        manifest = self.blob_store.get_snapshot_manifest(snap["version"]) or {}
        raw_tokens = manifest.get("stats", {}).get("raw_corpus_tokens", 12000)

        db_objects = [
            r for r in snap["results"] if r["entity_type"] != "business_term" or r["status"] != "UNKNOWN"
        ][:top_k]

        if not db_objects:
            return {
                "status": "UNKNOWN",
                "confidence": 0.0,
                "snapshot_version": snap["version"],
                "assets": [],
                "abstain_message": (
                    f"I don't know any verified database tables/views matching '{guard.sanitized_text}'. "
                    f"Please clarify the domain term or submit context via an Eligible Developer."
                ),
            }

        # Collect 1-hop lineage around top asset for pre-SQL join awareness
        sub = self.blob_store.traverse_lineage_subgraph(db_objects[0]["entity_id"], max_hops=1)
        packet = self.context_engineer.assemble_context(
            snapshot_version=snap["version"],
            matched_entities=db_objects,
            subgraph_edges=sub["edges"],
            raw_corpus_tokens=raw_tokens,
        )
        res = {
            "status": "OK",
            "query_intent": guard.sanitized_text,
            "database_filter": db_filter,
            "recommended_assets": db_objects,
            "context_packet": packet.to_dict(),
        }
        self.query_cache.set(cache_key, res, raw_query_text=guard.sanitized_text)
        return res

    def get_table_deep_context(self, asset_name_or_id: str) -> dict[str, Any]:
        """Answers: 'What is the exact business meaning, columns, and caveats of this table/view?'"""
        self.state_db.assert_serving_allowed()
        sub = self.blob_store.traverse_lineage_subgraph(asset_name_or_id, max_hops=1)
        anchor = sub.get("anchor")
        if not anchor or anchor["status"] == "UNKNOWN":
            return {
                "status": "UNKNOWN",
                "asset_requested": asset_name_or_id,
                "confidence": 0.0,
                "abstain_message": (
                    f"I don't know the meaning of '{asset_name_or_id}' — no verified card exists in Production KB."
                ),
            }

        upstream = [e for e in sub["edges"] if e["source_entity_id"] == anchor["entity_id"]]
        downstream = [e for e in sub["edges"] if e["target_entity_id"] == anchor["entity_id"]]
        return {
            "status": anchor["status"],
            "snapshot_version": sub["version"],
            "entity_id": anchor["entity_id"],
            "canonical_name": anchor["canonical_name"],
            "entity_type": anchor["entity_type"],
            "database_platform": anchor["database_platform"],
            "confidence": anchor["confidence"],
            "locked_by_manager": anchor["locked_by_manager"],
            "business_summary": anchor["active_summary"],
            "technical_metadata": anchor["metadata"],
            "outgoing_dependencies": upstream,
            "incoming_dependents": downstream,
            "card_markdown": self.blob_store.read_card_markdown(anchor["entity_id"], sub["version"]),
        }

    def get_lineage_subgraph(self, asset_name_or_id: str, hops: int = 2) -> dict[str, Any]:
        """Answers: 'How are tables, views, stored procedures, and scripts dependent across DBs?'"""
        self.state_db.assert_serving_allowed()
        sub = self.blob_store.traverse_lineage_subgraph(asset_name_or_id, max_hops=hops)
        if not sub["anchor"]:
            return {
                "status": "UNKNOWN",
                "confidence": 0.0,
                "abstain_message": f"Asset '{asset_name_or_id}' not found in verified lineage graph.",
            }
        return {"status": "OK", **sub}

    def export_source_catalog(self, source: str) -> dict[str, Any]:
        """Universal Open Catalog Export Contract for Safe Query & ANY Downstream SQL Gateway.

        Maps Knowledge Base governance states directly to standard catalog sureness tiers:
          - MANAGER_LOCKED (100%)         -> "final"
          - DEV_VERIFIED / CORROBORATED   -> "approved by developers"
          - AUTO_EXTRACTED                -> "seen in code"
          - DISPUTED                      -> "AI guess"
          - UNKNOWN                       -> "unknown"
        """
        self.state_db.assert_serving_allowed()
        clean_src = source.strip()
        cache_key = VersionedQueryCache.build_key(self._active_version(), "export_catalog", clean_src)
        cached = self.query_cache.get(cache_key, raw_query_text=clean_src)
        if cached is not None:
            return cached

        vid = self._active_version()
        # Read all table/view entities from active Production Snapshot via search or state listing
        snap_all = self.blob_store.search_snapshot(clean_src.replace("_", " "), top_k=100)
        # Also load full node list from active snapshot SQLite so filtering by source_group or platform is exact
        vid_actual, db_file = self.blob_store._get_version_db_path(vid)
        tables_dict: dict[str, dict[str, Any]] = {}
        joins_list: list[str] = []

        if vid_actual and db_file:
            import json as _json
            import sqlite3 as _sqlite3

            conn = _sqlite3.connect(str(db_file))
            conn.row_factory = _sqlite3.Row
            try:
                rows = conn.execute(
                    "SELECT * FROM kb_nodes WHERE entity_type IN ('table', 'view') ORDER BY canonical_name"
                ).fetchall()
                for r in rows:
                    meta = _json.loads(r["metadata_json"])
                    claims = _json.loads(r["claims_json"])
                    src_grp = str(meta.get("source_group", "")).lower()
                    plat = str(r["database_platform"]).lower()
                    req_low = clean_src.lower()

                    matches_source = (
                        src_grp == req_low
                        or plat == req_low
                        or (req_low.startswith(plat) and not src_grp)
                    )
                    if not matches_source:
                        continue

                    ent_sureness = self._map_status_to_sureness(r["status"], bool(r["locked_by_manager"]))
                    # Check if any column-specific claims were verified/locked by developers or Manager
                    col_claim_overrides: dict[str, tuple[str, str]] = {}
                    for clm in claims:
                        if clm.get("status") == "SUPERSEDED":
                            continue
                        attr = str(clm.get("attribute_name", ""))
                        if attr.startswith("column:"):
                            cname = attr.split(":", 1)[1].lower()
                            csure = (
                                "final"
                                if clm.get("status") == "MANAGER_LOCKED"
                                else (
                                    "approved by developers"
                                    if int(clm.get("authority_weight", 1)) >= 2 and clm.get("status") != "DISPUTED"
                                    else "AI guess"
                                )
                            )
                            col_claim_overrides[cname] = (clm["claim_value"], csure)

                    cols_out: dict[str, dict[str, Any]] = {}
                    for col in meta.get("columns", []):
                        col_name = col["name"]
                        default_sure = col.get("sureness") or ent_sureness
                        # Upgrade column sureness to 'final' if entire table was Manager-locked!
                        if r["locked_by_manager"]:
                            default_sure = "final"
                        meaning_val, sure_val = col_claim_overrides.get(
                            col_name.lower(), (col.get("desc", ""), default_sure)
                        )
                        col_entry: dict[str, Any] = {
                            "type": col.get("type", "VARCHAR"),
                            "meaning": meaning_val,
                            "sureness": sure_val,
                        }
                        if col.get("label"):
                            col_entry["label"] = col["label"]
                        cols_out[col_name] = col_entry

                    sch = meta.get("schema_name", "dbo")
                    raw_cname = r["canonical_name"]
                    qualified_name = raw_cname if "." in raw_cname else f"{sch}.{raw_cname}"

                    tables_dict[qualified_name] = {
                        "entity_id": r["entity_id"],
                        "purpose": r["active_summary"],
                        "one_row_is": meta.get("one_row_is") or f"One record in {qualified_name}.",
                        "rows": meta.get("approx_rows"),
                        "status": r["status"],
                        "confidence": float(r["confidence"]),
                        "sureness": ent_sureness,
                        "columns": cols_out,
                    }
                    for jk in meta.get("join_keys", []):
                        if jk not in joins_list:
                            joins_list.append(jk)
            finally:
                conn.close()

        result = {
            "source": clean_src,
            "snapshot_version": vid_actual,
            "provider": "agentic_knowledge_base",
            "about": f"Verified catalog exported from Agentic Knowledge Base snapshot {vid_actual}.",
            "tables": tables_dict,
            "joins": joins_list,
        }
        self.query_cache.set(cache_key, result, raw_query_text=clean_src)
        return result

    @staticmethod
    def _map_status_to_sureness(status: str, locked_by_manager: bool) -> str:
        if locked_by_manager or status == "MANAGER_LOCKED":
            return "final"
        if status in {"DEV_VERIFIED", "CORROBORATED"}:
            return "approved by developers"
        if status == "AUTO_EXTRACTED":
            return "seen in code"
        if status == "DISPUTED":
            return "AI guess"
        return "unknown"

    def validate_and_explain_sql(self, sql_query: str, dialect: str = "snowflake") -> dict[str, Any]:
        """Statically parses SQL via sqlglot, maps every table against Production KB, and flags caveats."""
        self.state_db.assert_serving_allowed()
        guard = SecurityGuardrails.inspect_and_sandbox(sql_query, source_label="mcp:validate_sql")
        parsed = SQLLineageParser.analyze_sql(guard.sanitized_text, dialect=dialect)

        resolved_tables: list[dict[str, Any]] = []
        unverified_tables: list[str] = []
        caveats: list[str] = []

        for tbl_name in parsed.source_objects + parsed.target_objects:
            short_name = tbl_name.split(".")[-1]
            hits = self.blob_store.search_snapshot(short_name, top_k=2)["results"]
            match = next(
                (
                    h
                    for h in hits
                    if h["canonical_name"].lower().endswith(short_name.lower())
                    or short_name.lower() in h["canonical_name"].lower()
                ),
                None,
            )
            if match and match["status"] != "UNKNOWN":
                resolved_tables.append(
                    {
                        "sql_reference": tbl_name,
                        "matched_entity_id": match["entity_id"],
                        "database_platform": match["database_platform"],
                        "confidence": match["confidence"],
                        "summary": match["active_summary"],
                    }
                )
                if match["database_platform"] not in {dialect.lower(), "cross_db"}:
                    caveats.append(
                        f"CROSS-DB DIALECT MISMATCH: `{tbl_name}` lives in `{match['database_platform']}`, "
                        f"not `{dialect}`!"
                    )
                if match.get("metadata", {}).get("operational_caveat"):
                    caveats.append(f"{match['canonical_name']}: {match['metadata']['operational_caveat']}")
            else:
                unverified_tables.append(tbl_name)

        if "VALID_FROM" in sql_query.upper() and "CURRENT_DATE" in sql_query.upper():
            caveats.append(
                "WARNING (Unconfirmed Cutoff Filter): `VALID_FROM < CURRENT_DATE()` excludes legitimate same-day "
                "intraday trades and does NOT stop old replayed transactions with refreshed VAULT_LOAD_TIMESTAMP_UTC."
            )

        confidence = 0.0 if (not resolved_tables and unverified_tables) else (
            0.50 if unverified_tables else round(
                sum(t["confidence"] for t in resolved_tables) / max(1, len(resolved_tables)), 2
            )
        )

        fallback_explanation = (
            f"Static `{dialect}` AST analysis ({', '.join(parsed.statement_types) or 'SQL'}): "
            f"References {len(resolved_tables)} verified KB asset(s) "
            f"({', '.join(t['matched_entity_id'] for t in resolved_tables) or 'none'}) "
            f"and {len(unverified_tables)} unknown object(s) ({', '.join(unverified_tables) or 'none'}). "
            + (f"Key warnings: {' | '.join(caveats)}" if caveats else "No operational warnings flagged.")
        )
        llm_explain = self.llm_client.generate(
            system_prompt=(
                "Explain the business meaning and operational caveats of this SQL query strictly using "
                "the verified Knowledge Base context provided. Never invent tables or columns."
            ),
            user_prompt=f"SQL ({dialect}):\n{guard.sanitized_text}\n\nVerified Assets:\n{resolved_tables}\n\nCaveats:\n{caveats}",
            fallback_text=fallback_explanation,
        )

        return {
            "status": "OK" if parsed.is_valid_ast else "AST_PARSE_WARNING",
            "dialect": dialect,
            "ast_valid": parsed.is_valid_ast,
            "safety_report": parsed.safety_report,
            "referenced_columns": parsed.columns_referenced,
            "where_predicates": parsed.where_predicates,
            "verified_kb_objects": resolved_tables,
            "unknown_objects": unverified_tables,
            "operational_warnings": caveats,
            "business_explanation": llm_explain.content,
            "confidence": confidence,
        }

    # ------------------------------------------------------------------
    # Interactive Bounded-Loop Chat Interface (Developers & Analysts)
    # ------------------------------------------------------------------
    def chat(
        self, message: str, session_id: str = "default_session", actor_id: str = "dev_user"
    ) -> dict[str, Any]:
        self.state_db.assert_serving_allowed()

        # Step 0: Security & Prompt Injection Firewall
        guard = SecurityGuardrails.inspect_and_sandbox(message, source_label=f"chat:{actor_id}")
        if not guard.is_safe:
            self.state_db.record_audit(
                actor_id, "CHAT_USER", "BLOCKED_PROMPT_INJECTION", session_id, {"threats": guard.threats_detected}
            )
            return {
                "answer": (
                    f"Request blocked by Prompt Injection Security Guardrail "
                    f"(detected: {', '.join(guard.threats_detected)})."
                ),
                "confidence": 0.0,
                "trust_tier": "BLOCKED_SECURITY_GUARDRAIL",
                "session_id": session_id,
                "guardrail_report": {
                    "is_safe": False,
                    "risk_score": guard.risk_score,
                    "threats": guard.threats_detected,
                },
            }

        clean_msg = guard.sanitized_text.strip()

        # Out-of-Scope / Personal / Chit-Chat Boundary Gate (0 DB reads, 0 LLM tokens!)
        if self.OUT_OF_SCOPE_PERSONAL_RE.match(clean_msg):
            return {
                "answer": (
                    "**Out of Scope (Confidence: 0%):** I am a domain-restricted Enterprise Database & "
                    "Lineage Knowledge Base Agent. I do not store personal user profiles or answer general "
                    "off-topic questions—ask me about tables, views, SQL queries, lineage, or business terms."
                ),
                "confidence": 0.0,
                "confidence_pct": 0,
                "trust_tier": "OUT_OF_SCOPE_REFUSAL",
                "session_id": session_id,
            }

        # Check if user is explicitly providing a temporary session definition ("Temporary: XYZ means ...")
        teach_match = self.TEMP_TEACH_RE.match(clean_msg)
        if teach_match:
            term_key, meaning_val = teach_match.group(1), teach_match.group(2)
            saved = self.state_db.set_ephemeral_session_hint(
                session_id=session_id,
                key_term=term_key,
                temp_meaning=meaning_val,
                created_by=actor_id,
                confidence=0.20,
            )
            return {
                "answer": (
                    f"Got it — stored temporary meaning for **`{term_key}`** in session `{session_id}` ONLY:\n\n"
                    f"> _{meaning_val}_\n\n"
                    f"**Confidence: 20% (Doubtful / Temporary Session Context).** "
                    f"This will NOT modify the Production Knowledge Base unless an Eligible Developer "
                    f"submits it for permanent governance review."
                ),
                "confidence": 0.20,
                "trust_tier": "TEMPORARY_SESSION_UNVERIFIED",
                "session_id": session_id,
                "temporary_hint_saved": saved,
            }

        # Version-bound O(1) Canonical + Semantic Paraphrase RAM Cache Check
        chat_cache_key = VersionedQueryCache.build_key(
            self._active_version(), "chat", clean_msg, self._session_fingerprint(session_id)
        )
        cached_chat = self.query_cache.get(chat_cache_key, raw_query_text=clean_msg)
        if cached_chat is not None:
            cached_chat["session_id"] = session_id
            return cached_chat

        # Run Bounded 4-Step Agentic Loop (Plan -> Retrieve -> Expand Lineage -> Critique/Synthesize)
        loop = AgenticLoopRunner(
            max_steps=self.settings.max_agent_loop_steps,
            kill_switch_check=self.state_db.assert_serving_allowed,
        )

        def step_1_plan(state: dict[str, Any]) -> tuple[str, str, float, bool]:
            acronyms_in_q = re.findall(r"\b([A-Z]{2,6}(?:_[A-Z0-9]+)*)\b", clean_msg)
            state["focus_tokens"] = acronyms_in_q
            return (
                "Analyze user intent, extract candidate identifiers/acronyms, and check session scratchpad.",
                f"Identified focus identifiers: {acronyms_in_q or ['general semantic query']}",
                0.20,
                False,
            )

        def step_2_retrieve(state: dict[str, Any]) -> tuple[str, str, float, bool]:
            snap = self.tool_registry.invoke("search_snapshot_cards", query=clean_msg, top_k=5)
            state["snapshot_version"] = snap["version"]
            state["matched_entities"] = snap["results"]
            all_hints = self.state_db.get_ephemeral_session_hints(session_id)
            relevant_hints = [
                h for h in all_hints if h["key_term"].lower() in clean_msg.lower()
            ]
            state["session_hints"] = relevant_hints
            top_conf = max((e["confidence"] for e in snap["results"]), default=0.0)
            return (
                "Invoke registered tool `search_snapshot_cards` + check isolated session hints.",
                f"Snapshot={snap['version']} returned {len(snap['results'])} card(s) and {len(relevant_hints)} session hint(s).",
                top_conf,
                False,
            )

        def step_3_lineage(state: dict[str, Any]) -> tuple[str, str, float, bool]:
            ents = state.get("matched_entities", [])
            edges: list[dict[str, Any]] = []
            if ents:
                sub = self.tool_registry.invoke(
                    "traverse_graph_lineage", asset_query=ents[0]["entity_id"], max_hops=2
                )
                edges = sub["edges"]
            state["subgraph_edges"] = edges
            return (
                "Invoke registered tool `traverse_graph_lineage` around primary matched anchor.",
                f"Expanded {len(edges)} verified lineage edge(s) across SQL Server / Oracle / Snowflake.",
                max((e["confidence"] for e in ents), default=0.0),
                False,
            )

        def step_4_critique_and_synthesize(state: dict[str, Any]) -> tuple[str, str, float, bool]:
            manifest = self.blob_store.get_snapshot_manifest(state.get("snapshot_version")) or {}
            raw_tokens = manifest.get("stats", {}).get("raw_corpus_tokens", 12000)

            # Check if the user specifically asked about an UNKNOWN entity or completely unindexed term
            focus_tokens: list[str] = state.get("focus_tokens", [])
            matched: list[dict[str, Any]] = state.get("matched_entities", [])
            session_hints: list[dict[str, Any]] = state.get("session_hints", [])

            explicit_unknowns = [
                e for e in matched
                if e["status"] == "UNKNOWN" and e["canonical_name"].upper() in [t.upper() for t in focus_tokens]
            ]
            unmatched_acronyms = [
                t for t in focus_tokens
                if len(t) >= 3
                and not any(t.lower() in e["canonical_name"].lower() or t.lower() in e["active_summary"].lower() for e in matched if e["status"] != "UNKNOWN")
                and not any(t.lower() == h["key_term"].lower() for h in session_hints)
            ]

            # If asking specifically "what is/means X" and X is unknown/unmatched -> STRICT ABSTENTION!
            asking_definition = bool(
                re.search(r"\b(what\s+is|what\s+does|meaning\s+of|define|stand\s+for|explain)\b", clean_msg, re.IGNORECASE)
            )
            if (explicit_unknowns or (asking_definition and unmatched_acronyms and not session_hints)) and (
                not [e for e in matched if e["status"] != "UNKNOWN" and e["canonical_name"].upper() in [t.upper() for t in focus_tokens]]
            ):
                missing_label = (
                    explicit_unknowns[0]["canonical_name"] if explicit_unknowns else unmatched_acronyms[0]
                )
                state["outcome_status"] = "ABSTAIN_UNKNOWN"
                packet = self.context_engineer.assemble_context(
                    snapshot_version=state.get("snapshot_version"),
                    matched_entities=[],
                    subgraph_edges=[],
                    session_hints=[],
                    raw_corpus_tokens=raw_tokens,
                )
                state["context_packet"] = packet.to_dict()
                state["answer"] = (
                    f"**I don't know what `{missing_label}` means (Confidence: 0% — UNKNOWN).**\n\n"
                    f"`{missing_label}` is not defined in the verified Production Knowledge Base (`{state.get('snapshot_version')}`). "
                    f"I refuse to guess or hallucinate.\n\n"
                    f"- **Temporary Session Teaching:** Reply with `Temporary: {missing_label} means <your explanation>` "
                    f"and I will use it strictly inside your session at **20% (unverified) confidence**.\n"
                    f"- **Permanent Governance:** An Eligible Developer can answer the open Ambiguity Ticket so the Manager can review/lock it."
                )
                return (
                    "Epistemic uncertainty gate triggered: requested identifier lacks verified claims.",
                    f"Abstained cleanly at 0% confidence on '{missing_label}'.",
                    0.0,
                    True,
                )

            packet = self.context_engineer.assemble_context(
                snapshot_version=state.get("snapshot_version"),
                matched_entities=matched,
                subgraph_edges=state.get("subgraph_edges", []),
                session_hints=session_hints,
                raw_corpus_tokens=raw_tokens,
            )
            state["context_packet"] = packet.to_dict()

            if packet.overall_confidence == 0.0:
                state["outcome_status"] = "ABSTAIN_UNKNOWN"
                state["answer"] = (
                    "**I don't know (Confidence: 0%).** This topic is not covered in the verified Production Knowledge Base. "
                    "If you know what it means, teach me temporarily with `Temporary: <TERM> means <explanation>`."
                )
                return (
                    "No grounded entities or session hints matched above threshold.",
                    "Returned explicit 0% abstention.",
                    0.0,
                    True,
                )

            state["outcome_status"] = (
                "PARTIAL_DISPUTED" if packet.trust_tier == "DISPUTED_PENDING_MANAGER" else "GROUNDED_ANSWER"
            )
            fallback_ans = self._build_deterministic_answer(clean_msg, packet)
            llm_resp = self.llm_client.generate(
                system_prompt=(
                    "You are an enterprise Data & SQL Architecture Context Assistant. "
                    "Answer ONLY using facts inside the verified Context Packet below. "
                    "Explicitly mention database platforms (SQL Server, Oracle, Snowflake), lineage dependencies, "
                    "and operational caveats or disputed/temporary warnings. Never invent columns or definitions."
                ),
                user_prompt=f"Context Packet:\n{packet.context_markdown}\n\nQuestion:\n{guard.sandboxed_prompt_block}",
                fallback_text=fallback_ans,
            )
            state["answer"] = llm_resp.content
            state["llm_provider_used"] = llm_resp.provider_used
            return (
                "Verified citations and synthesized token-optimized grounded response.",
                f"Assembled {packet.assembled_tokens_est} tokens ({packet.token_savings_pct}% saved vs raw corpus).",
                packet.overall_confidence,
                True,
            )

        loop_result = loop.run_staged_loop(
            goal=clean_msg,
            step_handlers=[
                ("PLAN", "intent_and_identifier_parse", step_1_plan),
                ("ACT", "hybrid_snapshot_retrieval", step_2_retrieve),
                ("OBSERVE", "multi_hop_lineage_expansion", step_3_lineage),
                ("CRITIQUE", "epistemic_verification_and_synthesis", step_4_critique_and_synthesize),
            ],
        )

        payload = loop_result.payload
        chat_out = {
            "answer": payload.get("answer", ""),
            "confidence": loop_result.final_confidence,
            "confidence_pct": int(round(loop_result.final_confidence * 100)),
            "trust_tier": payload.get("context_packet", {}).get("trust_tier", loop_result.outcome_status),
            "session_id": session_id,
            "context_packet": payload.get("context_packet", {}),
            "loop_trace": loop_result.to_dict(),
            "guardrail_report": {
                "is_safe": True,
                "risk_score": guard.risk_score,
                "redactions_applied": guard.redactions_applied,
            },
        }
        self.query_cache.set(chat_cache_key, chat_out, raw_query_text=clean_msg)
        return chat_out

    @staticmethod
    def _build_deterministic_answer(question: str, packet: Any) -> str:
        lines = [
            f"**Grounded Context (`{packet.snapshot_version}` | Trust: `{packet.trust_tier}` | "
            f"Confidence: `{int(round(packet.overall_confidence * 100))}%`)**",
            "",
        ]
        if packet.warnings:
            for w in packet.warnings:
                lines.append(f"> **Warning:** {w}")
            lines.append("")
        lines.append(packet.context_markdown)
        return "\n".join(lines)

"""Transactional Operational Control State DB (SQLite-WAL, PostgreSQL-schema compatible).

Stores:
- Global Emergency Kill Switch state (ACTIVE, FREEZE_BUILD, KILL_ALL)
- 7-Stage Airflow-style DAG runs and per-node color states (Grey, Light Green, Dark Green, Amber, Red)
- Entities & Bi-Temporal Immutable Claims Ledger (0% -> 80% Dev -> 90% Corroborated -> 40% Disputed -> 100% Manager Locked)
- Cross-DB Lineage Edges (SQL Server, Oracle, Snowflake, Python/Scripts)
- Open Ambiguity & Conflict Escalation Tickets
- Isolated Ephemeral Chat Session Scratchpad (10%-30% confidence, never pollutes Production KB)
- Notifications Inbox & Immutable Security Audit Trail
"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class KillSwitchEngagedError(RuntimeError):
    """Raised when an operation is blocked by the Manager's Global Emergency Kill Switch."""

    def __init__(self, mode: str, message: str):
        super().__init__(message)
        self.mode = mode


class StateDB:
    """Thread-safe WAL-enabled operational control plane."""

    DAG_STAGE_DEFINITIONS: list[tuple[int, str, str]] = [
        (1, "raw_file_scan", "1. Raw File & Hash Scan"),
        (2, "lineage_sync", "2. SQL AST & Collibra Lineage Sync"),
        (3, "agentic_extraction", "3. Agentic Entity & Claim Extraction Loop"),
        (4, "gap_conflict_check", "4. Epistemic Gap & Conflict Detection"),
        (5, "human_governance_gate", "5. Human Alert & Governance Gate"),
        (6, "compile_snapshot", "6. Compile Hybrid Snapshot Bundle (vNext)"),
        (7, "publish_registry", "7. Validate & Publish Snapshot Registry"),
    ]

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS system_control (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    kill_switch_mode TEXT NOT NULL DEFAULT 'ACTIVE',
                    reason TEXT NOT NULL DEFAULT 'System operating normally',
                    updated_by TEXT NOT NULL DEFAULT 'system',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS ingested_files (
                    file_path TEXT PRIMARY KEY,
                    sha256_hash TEXT NOT NULL,
                    raw_token_estimate INTEGER NOT NULL DEFAULT 0,
                    last_ingested_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS entities (
                    entity_id TEXT PRIMARY KEY,
                    entity_type TEXT NOT NULL,
                    canonical_name TEXT NOT NULL,
                    database_platform TEXT NOT NULL DEFAULT 'domain',
                    status TEXT NOT NULL DEFAULT 'UNKNOWN',
                    confidence REAL NOT NULL DEFAULT 0.0,
                    locked_by_manager INTEGER NOT NULL DEFAULT 0,
                    active_summary TEXT NOT NULL DEFAULT '',
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS claims_ledger (
                    claim_id TEXT PRIMARY KEY,
                    entity_id TEXT NOT NULL REFERENCES entities(entity_id) ON DELETE CASCADE,
                    attribute_name TEXT NOT NULL DEFAULT 'business_meaning',
                    claim_value TEXT NOT NULL,
                    author_id TEXT NOT NULL,
                    author_role TEXT NOT NULL,
                    authority_weight INTEGER NOT NULL DEFAULT 1,
                    status TEXT NOT NULL DEFAULT 'ACTIVE',
                    confidence REAL NOT NULL DEFAULT 0.70,
                    source_citation TEXT NOT NULL DEFAULT '',
                    valid_from TEXT NOT NULL,
                    superseded_at TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_claims_entity ON claims_ledger(entity_id, status);

                CREATE TABLE IF NOT EXISTS lineage_edges (
                    edge_id TEXT PRIMARY KEY,
                    source_entity_id TEXT NOT NULL,
                    target_entity_id TEXT NOT NULL,
                    relation_type TEXT NOT NULL,
                    provenance TEXT NOT NULL,
                    confidence REAL NOT NULL DEFAULT 0.90,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    updated_at TEXT NOT NULL,
                    UNIQUE(source_entity_id, target_entity_id, relation_type)
                );

                CREATE INDEX IF NOT EXISTS idx_edges_src ON lineage_edges(source_entity_id);
                CREATE INDEX IF NOT EXISTS idx_edges_tgt ON lineage_edges(target_entity_id);

                CREATE TABLE IF NOT EXISTS ambiguity_tickets (
                    ticket_id TEXT PRIMARY KEY,
                    entity_id TEXT NOT NULL,
                    term_or_object TEXT NOT NULL,
                    question_text TEXT NOT NULL,
                    context_snippet TEXT NOT NULL DEFAULT '',
                    source_file TEXT NOT NULL DEFAULT '',
                    ticket_type TEXT NOT NULL DEFAULT 'MISSING_DEFINITION',
                    assigned_role TEXT NOT NULL DEFAULT 'ELIGIBLE_DEV',
                    status TEXT NOT NULL DEFAULT 'OPEN',
                    competing_claims_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL,
                    resolved_at TEXT,
                    resolved_by TEXT
                );

                CREATE TABLE IF NOT EXISTS dag_runs (
                    run_id TEXT PRIMARY KEY,
                    trigger_source TEXT NOT NULL,
                    triggered_by TEXT NOT NULL,
                    overall_status TEXT NOT NULL DEFAULT 'RUNNING',
                    produced_version TEXT,
                    summary_json TEXT NOT NULL DEFAULT '{}',
                    started_at TEXT NOT NULL,
                    finished_at TEXT
                );

                CREATE TABLE IF NOT EXISTS dag_stages (
                    run_id TEXT NOT NULL REFERENCES dag_runs(run_id) ON DELETE CASCADE,
                    stage_order INTEGER NOT NULL,
                    stage_key TEXT NOT NULL,
                    stage_label TEXT NOT NULL,
                    color_state TEXT NOT NULL DEFAULT 'GREY_QUEUED',
                    logs_json TEXT NOT NULL DEFAULT '[]',
                    metrics_json TEXT NOT NULL DEFAULT '{}',
                    started_at TEXT,
                    finished_at TEXT,
                    PRIMARY KEY (run_id, stage_order)
                );

                CREATE TABLE IF NOT EXISTS ephemeral_sessions (
                    session_id TEXT NOT NULL,
                    key_term TEXT NOT NULL,
                    temp_meaning TEXT NOT NULL,
                    confidence REAL NOT NULL DEFAULT 0.20,
                    created_by TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (session_id, key_term)
                );

                CREATE TABLE IF NOT EXISTS notifications_inbox (
                    notif_id TEXT PRIMARY KEY,
                    recipient TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    body TEXT NOT NULL,
                    severity TEXT NOT NULL DEFAULT 'INFO',
                    related_ticket_id TEXT,
                    delivery_channel TEXT NOT NULL DEFAULT 'IN_APP_AND_SMTP_QUEUE',
                    is_read INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_logs (
                    audit_id TEXT PRIMARY KEY,
                    actor_id TEXT NOT NULL,
                    actor_role TEXT NOT NULL,
                    action TEXT NOT NULL,
                    target_id TEXT NOT NULL,
                    details_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                """
            )
            row = conn.execute("SELECT id FROM system_control WHERE id = 1").fetchone()
            if not row:
                conn.execute(
                    "INSERT INTO system_control (id, kill_switch_mode, reason, updated_by, updated_at) "
                    "VALUES (1, 'ACTIVE', 'Initial startup', 'system', ?)",
                    (utc_now_iso(),),
                )

    # ------------------------------------------------------------------
    # Kill Switch & Audit Controls
    # ------------------------------------------------------------------
    def get_kill_switch(self) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM system_control WHERE id = 1").fetchone()
            return dict(row) if row else {"kill_switch_mode": "ACTIVE"}

    def set_kill_switch(self, mode: str, actor_id: str, actor_role: str, reason: str) -> dict[str, Any]:
        valid_modes = {"ACTIVE", "FREEZE_BUILD", "KILL_ALL"}
        if mode not in valid_modes:
            raise ValueError(f"Invalid kill switch mode '{mode}'. Expected one of {sorted(valid_modes)}")
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE system_control SET kill_switch_mode = ?, reason = ?, updated_by = ?, updated_at = ? WHERE id = 1",
                (mode, reason, actor_id, now),
            )
            # If freezing or killing, halt any in-flight DAG runs immediately
            if mode in {"FREEZE_BUILD", "KILL_ALL"}:
                conn.execute(
                    "UPDATE dag_runs SET overall_status = 'KILLED', finished_at = ? WHERE overall_status = 'RUNNING'",
                    (now,),
                )
                conn.execute(
                    "UPDATE dag_stages SET color_state = 'RED_FAILED', finished_at = ? "
                    "WHERE color_state IN ('LIGHT_GREEN_RUNNING', 'GREY_QUEUED') "
                    "AND run_id IN (SELECT run_id FROM dag_runs WHERE overall_status = 'KILLED')",
                    (now,),
                )
        self.record_audit(actor_id, actor_role, f"SET_KILL_SWITCH_{mode}", "system_control", {"reason": reason})
        return self.get_kill_switch()

    def assert_serving_allowed(self) -> None:
        state = self.get_kill_switch()
        if state["kill_switch_mode"] == "KILL_ALL":
            raise KillSwitchEngagedError(
                "KILL_ALL",
                f"Service halted by Manager Kill Switch ({state.get('reason', 'Emergency lockdown')}).",
            )

    def assert_build_allowed(self) -> None:
        state = self.get_kill_switch()
        if state["kill_switch_mode"] in {"FREEZE_BUILD", "KILL_ALL"}:
            raise KillSwitchEngagedError(
                state["kill_switch_mode"],
                f"Pipeline execution blocked by Manager Kill Switch mode={state['kill_switch_mode']} "
                f"({state.get('reason', '')}).",
            )

    def record_audit(
        self, actor_id: str, actor_role: str, action: str, target_id: str, details: dict[str, Any] | None = None
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO audit_logs (audit_id, actor_id, actor_role, action, target_id, details_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    f"aud_{uuid.uuid4().hex[:12]}",
                    actor_id,
                    actor_role,
                    action,
                    target_id,
                    json.dumps(details or {}),
                    utc_now_iso(),
                ),
            )

    def list_audit_logs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_logs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
            result = []
            for r in rows:
                d = dict(r)
                d["details"] = json.loads(d.pop("details_json", "{}"))
                result.append(d)
            return result

    # ------------------------------------------------------------------
    # Airflow-Style 7-Stage DAG Runs
    # ------------------------------------------------------------------
    def create_dag_run(self, trigger_source: str, triggered_by: str) -> str:
        run_id = f"dag_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO dag_runs (run_id, trigger_source, triggered_by, overall_status, started_at) "
                "VALUES (?, ?, ?, 'RUNNING', ?)",
                (run_id, trigger_source, triggered_by, now),
            )
            for order, key, label in self.DAG_STAGE_DEFINITIONS:
                conn.execute(
                    "INSERT INTO dag_stages (run_id, stage_order, stage_key, stage_label, color_state) "
                    "VALUES (?, ?, ?, ?, 'GREY_QUEUED')",
                    (run_id, order, key, label),
                )
        return run_id

    def update_dag_stage(
        self,
        run_id: str,
        stage_order: int,
        color_state: str,
        log_line: str | None = None,
        metrics: dict[str, Any] | None = None,
    ) -> None:
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT logs_json, metrics_json, started_at FROM dag_stages WHERE run_id = ? AND stage_order = ?",
                (run_id, stage_order),
            ).fetchone()
            if not row:
                return
            logs = json.loads(row["logs_json"])
            if log_line:
                logs.append(f"[{now[11:19]}] {log_line}")
            merged_metrics = json.loads(row["metrics_json"])
            if metrics:
                merged_metrics.update(metrics)
            started_at = row["started_at"] or (now if color_state == "LIGHT_GREEN_RUNNING" else None)
            finished_at = (
                now
                if color_state in {"DARK_GREEN_SUCCESS", "AMBER_AWAITING_HUMAN", "RED_FAILED"}
                else None
            )
            conn.execute(
                "UPDATE dag_stages SET color_state = ?, logs_json = ?, metrics_json = ?, "
                "started_at = COALESCE(started_at, ?), finished_at = COALESCE(?, finished_at) "
                "WHERE run_id = ? AND stage_order = ?",
                (
                    color_state,
                    json.dumps(logs),
                    json.dumps(merged_metrics),
                    started_at,
                    finished_at,
                    run_id,
                    stage_order,
                ),
            )

    def complete_dag_run(
        self, run_id: str, overall_status: str, produced_version: str | None = None, summary: dict[str, Any] | None = None
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE dag_runs SET overall_status = ?, produced_version = ?, summary_json = ?, finished_at = ? "
                "WHERE run_id = ?",
                (overall_status, produced_version, json.dumps(summary or {}), utc_now_iso(), run_id),
            )

    def get_dag_run(self, run_id: str | None = None) -> dict[str, Any] | None:
        with self._connect() as conn:
            if run_id:
                run_row = conn.execute("SELECT * FROM dag_runs WHERE run_id = ?", (run_id,)).fetchone()
            else:
                run_row = conn.execute("SELECT * FROM dag_runs ORDER BY started_at DESC LIMIT 1").fetchone()
            if not run_row:
                return None
            run_dict = dict(run_row)
            run_dict["summary"] = json.loads(run_dict.pop("summary_json", "{}"))
            stages = conn.execute(
                "SELECT * FROM dag_stages WHERE run_id = ? ORDER BY stage_order ASC",
                (run_dict["run_id"],),
            ).fetchall()
            stage_list = []
            for s in stages:
                sd = dict(s)
                sd["logs"] = json.loads(sd.pop("logs_json", "[]"))
                sd["metrics"] = json.loads(sd.pop("metrics_json", "{}"))
                stage_list.append(sd)
            run_dict["stages"] = stage_list
            return run_dict

    def list_dag_runs(self, limit: int = 15) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT run_id FROM dag_runs ORDER BY started_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [r for row in rows if (r := self.get_dag_run(row["run_id"])) is not None]

    # ------------------------------------------------------------------
    # Entities, Bi-Temporal Claims Ledger & Lineage Graph
    # ------------------------------------------------------------------
    def get_entity(self, entity_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM entities WHERE entity_id = ?", (entity_id,)).fetchone()
            if not row:
                return None
            ent = dict(row)
            ent["locked_by_manager"] = bool(ent["locked_by_manager"])
            ent["metadata"] = json.loads(ent.pop("metadata_json", "{}"))
            claims = conn.execute(
                "SELECT * FROM claims_ledger WHERE entity_id = ? ORDER BY valid_from DESC",
                (entity_id,),
            ).fetchall()
            ent["claims"] = [dict(c) for c in claims]
            return ent

    def find_entity_by_name(self, name_or_id: str) -> dict[str, Any] | None:
        needle = name_or_id.strip()
        direct = self.get_entity(needle)
        if direct:
            return direct
        with self._connect() as conn:
            row = conn.execute(
                "SELECT entity_id FROM entities "
                "WHERE LOWER(canonical_name) = LOWER(?) OR LOWER(entity_id) LIKE LOWER(?) "
                "ORDER BY confidence DESC LIMIT 1",
                (needle, f"%:{needle}"),
            ).fetchone()
            if not row:
                row = conn.execute(
                    "SELECT entity_id FROM entities WHERE LOWER(canonical_name) LIKE LOWER(?) "
                    "ORDER BY confidence DESC LIMIT 1",
                    (f"%{needle}%",),
                ).fetchone()
            return self.get_entity(row["entity_id"]) if row else None

    def list_entities(self, entity_type: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
        query = "SELECT * FROM entities WHERE 1=1"
        params: list[Any] = []
        if entity_type:
            query += " AND entity_type = ?"
            params.append(entity_type)
        if status:
            query += " AND status = ?"
            params.append(status)
        query += " ORDER BY entity_type ASC, canonical_name ASC"
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["locked_by_manager"] = bool(d["locked_by_manager"])
                d["metadata"] = json.loads(d.pop("metadata_json", "{}"))
                out.append(d)
            return out

    def upsert_entity_shell(
        self,
        entity_id: str,
        entity_type: str,
        canonical_name: str,
        database_platform: str = "domain",
        status: str = "UNKNOWN",
        confidence: float = 0.0,
        active_summary: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Insert entity or enrich metadata without ever downgrading Manager-locked or higher-confidence human truth."""
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            existing = conn.execute("SELECT * FROM entities WHERE entity_id = ?", (entity_id,)).fetchone()
            if not existing:
                conn.execute(
                    "INSERT INTO entities (entity_id, entity_type, canonical_name, database_platform, status, "
                    "confidence, locked_by_manager, active_summary, metadata_json, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?)",
                    (
                        entity_id,
                        entity_type,
                        canonical_name,
                        database_platform,
                        status,
                        confidence,
                        active_summary,
                        json.dumps(metadata or {}),
                        now,
                    ),
                )
            else:
                merged_meta = json.loads(existing["metadata_json"])
                if metadata:
                    merged_meta.update(metadata)
                # Respect Manager Lock and Human Verification hierarchy
                if existing["locked_by_manager"] or existing["status"] in {
                    "MANAGER_LOCKED",
                    "DEV_VERIFIED",
                    "CORROBORATED",
                    "DISPUTED",
                }:
                    conn.execute(
                        "UPDATE entities SET metadata_json = ?, database_platform = CASE "
                        "WHEN database_platform = 'domain' AND ? != 'domain' THEN ? ELSE database_platform END, "
                        "updated_at = ? WHERE entity_id = ?",
                        (json.dumps(merged_meta), database_platform, database_platform, now, entity_id),
                    )
                else:
                    new_conf = max(float(existing["confidence"]), confidence)
                    new_summary = active_summary if active_summary else existing["active_summary"]
                    new_status = status if confidence >= float(existing["confidence"]) else existing["status"]
                    conn.execute(
                        "UPDATE entities SET status = ?, confidence = ?, active_summary = ?, "
                        "metadata_json = ?, updated_at = ? WHERE entity_id = ?",
                        (new_status, new_conf, new_summary, json.dumps(merged_meta), now, entity_id),
                    )
        return self.get_entity(entity_id) or {}

    def add_claim_row(
        self,
        entity_id: str,
        attribute_name: str,
        claim_value: str,
        author_id: str,
        author_role: str,
        authority_weight: int,
        status: str,
        confidence: float,
        source_citation: str,
    ) -> str:
        claim_id = f"clm_{uuid.uuid4().hex[:12]}"
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO claims_ledger (claim_id, entity_id, attribute_name, claim_value, author_id, "
                "author_role, authority_weight, status, confidence, source_citation, valid_from) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    claim_id,
                    entity_id,
                    attribute_name,
                    claim_value,
                    author_id,
                    author_role,
                    authority_weight,
                    status,
                    confidence,
                    source_citation,
                    now,
                ),
            )
        return claim_id

    def update_entity_governance_state(
        self,
        entity_id: str,
        status: str,
        confidence: float,
        active_summary: str,
        locked_by_manager: bool = False,
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE entities SET status = ?, confidence = ?, active_summary = ?, "
                "locked_by_manager = ?, updated_at = ? WHERE entity_id = ?",
                (status, confidence, active_summary, 1 if locked_by_manager else 0, utc_now_iso(), entity_id),
            )

    def supersede_claims(self, entity_id: str, attribute_name: str, except_claim_id: str | None = None) -> None:
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            if except_claim_id:
                conn.execute(
                    "UPDATE claims_ledger SET status = 'SUPERSEDED', superseded_at = ? "
                    "WHERE entity_id = ? AND attribute_name = ? AND claim_id != ? AND status != 'SUPERSEDED'",
                    (now, entity_id, attribute_name, except_claim_id),
                )
            else:
                conn.execute(
                    "UPDATE claims_ledger SET status = 'SUPERSEDED', superseded_at = ? "
                    "WHERE entity_id = ? AND attribute_name = ? AND status != 'SUPERSEDED'",
                    (now, entity_id, attribute_name),
                )

    def mark_claims_disputed(self, entity_id: str, attribute_name: str) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE claims_ledger SET status = 'DISPUTED' "
                "WHERE entity_id = ? AND attribute_name = ? AND status IN ('ACTIVE', 'CORROBORATED', 'DISPUTED')",
                (entity_id, attribute_name),
            )
            rows = conn.execute(
                "SELECT * FROM claims_ledger WHERE entity_id = ? AND attribute_name = ? AND status = 'DISPUTED' "
                "ORDER BY valid_from ASC",
                (entity_id, attribute_name),
            ).fetchall()
            return [dict(r) for r in rows]

    def upsert_lineage_edge(
        self,
        source_entity_id: str,
        target_entity_id: str,
        relation_type: str,
        provenance: str,
        confidence: float = 0.90,
        metadata: dict[str, Any] | None = None,
    ) -> str:
        edge_id = f"edg_{uuid.uuid4().hex[:12]}"
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO lineage_edges (edge_id, source_entity_id, target_entity_id, relation_type, "
                "provenance, confidence, metadata_json, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(source_entity_id, target_entity_id, relation_type) DO UPDATE SET "
                "provenance = excluded.provenance, confidence = MAX(lineage_edges.confidence, excluded.confidence), "
                "metadata_json = excluded.metadata_json, updated_at = excluded.updated_at",
                (
                    edge_id,
                    source_entity_id,
                    target_entity_id,
                    relation_type,
                    provenance,
                    confidence,
                    json.dumps(metadata or {}),
                    now,
                ),
            )
        return edge_id

    def list_lineage_edges(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM lineage_edges ORDER BY source_entity_id, relation_type").fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["metadata"] = json.loads(d.pop("metadata_json", "{}"))
                out.append(d)
            return out

    # ------------------------------------------------------------------
    # Ambiguity Tickets, Notifications & Ephemeral Session Scratchpad
    # ------------------------------------------------------------------
    def create_or_update_ticket(
        self,
        entity_id: str,
        term_or_object: str,
        question_text: str,
        context_snippet: str = "",
        source_file: str = "",
        ticket_type: str = "MISSING_DEFINITION",
        assigned_role: str = "ELIGIBLE_DEV",
        competing_claims: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM ambiguity_tickets WHERE entity_id = ? AND ticket_type = ? AND status = 'OPEN'",
                (entity_id, ticket_type),
            ).fetchone()
            if existing:
                ticket_id = existing["ticket_id"]
                conn.execute(
                    "UPDATE ambiguity_tickets SET question_text = ?, competing_claims_json = ?, assigned_role = ? "
                    "WHERE ticket_id = ?",
                    (question_text, json.dumps(competing_claims or []), assigned_role, ticket_id),
                )
            else:
                ticket_id = f"tkt_{uuid.uuid4().hex[:10]}"
                conn.execute(
                    "INSERT INTO ambiguity_tickets (ticket_id, entity_id, term_or_object, question_text, "
                    "context_snippet, source_file, ticket_type, assigned_role, status, competing_claims_json, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?, ?)",
                    (
                        ticket_id,
                        entity_id,
                        term_or_object,
                        question_text,
                        context_snippet,
                        source_file,
                        ticket_type,
                        assigned_role,
                        json.dumps(competing_claims or []),
                        now,
                    ),
                )
            row = conn.execute("SELECT * FROM ambiguity_tickets WHERE ticket_id = ?", (ticket_id,)).fetchone()
            d = dict(row)
            d["competing_claims"] = json.loads(d.pop("competing_claims_json", "[]"))
            return d

    def resolve_tickets_for_entity(self, entity_id: str, resolved_by: str, ticket_type: str | None = None) -> None:
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            if ticket_type:
                conn.execute(
                    "UPDATE ambiguity_tickets SET status = 'RESOLVED', resolved_at = ?, resolved_by = ? "
                    "WHERE entity_id = ? AND ticket_type = ? AND status = 'OPEN'",
                    (now, resolved_by, entity_id, ticket_type),
                )
            else:
                conn.execute(
                    "UPDATE ambiguity_tickets SET status = 'RESOLVED', resolved_at = ?, resolved_by = ? "
                    "WHERE entity_id = ? AND status = 'OPEN'",
                    (now, resolved_by, entity_id),
                )

    def list_tickets(self, status: str | None = None, assigned_role: str | None = None) -> list[dict[str, Any]]:
        query = "SELECT * FROM ambiguity_tickets WHERE 1=1"
        params: list[Any] = []
        if status:
            query += " AND status = ?"
            params.append(status)
        if assigned_role:
            query += " AND assigned_role = ?"
            params.append(assigned_role)
        query += " ORDER BY created_at DESC"
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["competing_claims"] = json.loads(d.pop("competing_claims_json", "[]"))
                out.append(d)
            return out

    def add_notification(
        self,
        recipient: str,
        subject: str,
        body: str,
        severity: str = "INFO",
        related_ticket_id: str | None = None,
        delivery_channel: str = "IN_APP_AND_SMTP_QUEUE",
    ) -> str:
        notif_id = f"ntf_{uuid.uuid4().hex[:10]}"
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO notifications_inbox (notif_id, recipient, subject, body, severity, "
                "related_ticket_id, delivery_channel, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (notif_id, recipient, subject, body, severity, related_ticket_id, delivery_channel, utc_now_iso()),
            )
        return notif_id

    def list_notifications(self, recipient: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if recipient:
                rows = conn.execute(
                    "SELECT * FROM notifications_inbox WHERE recipient = ? ORDER BY created_at DESC LIMIT ?",
                    (recipient, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM notifications_inbox ORDER BY created_at DESC LIMIT ?", (limit,)
                ).fetchall()
            return [dict(r) for r in rows]

    def set_ephemeral_session_hint(
        self, session_id: str, key_term: str, temp_meaning: str, created_by: str, confidence: float = 0.20
    ) -> dict[str, Any]:
        """Store temporary unverified user teaching strictly isolated to session_id (10%-30% confidence)."""
        clamped_conf = max(0.10, min(0.30, confidence))
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO ephemeral_sessions (session_id, key_term, temp_meaning, confidence, created_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(session_id, key_term) DO UPDATE SET "
                "temp_meaning = excluded.temp_meaning, confidence = excluded.confidence, created_at = excluded.created_at",
                (session_id, key_term.strip(), temp_meaning.strip(), clamped_conf, created_by, now),
            )
        return {
            "session_id": session_id,
            "key_term": key_term.strip(),
            "temp_meaning": temp_meaning.strip(),
            "confidence": clamped_conf,
            "isolation_scope": "EPHEMERAL_SESSION_ONLY_NEVER_IN_PROD_KB",
        }

    def get_ephemeral_session_hints(self, session_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM ephemeral_sessions WHERE session_id = ? ORDER BY created_at DESC",
                (session_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def record_ingested_file(self, file_path: str, sha256_hash: str, raw_token_estimate: int) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO ingested_files (file_path, sha256_hash, raw_token_estimate, last_ingested_at) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(file_path) DO UPDATE SET "
                "sha256_hash = excluded.sha256_hash, raw_token_estimate = excluded.raw_token_estimate, "
                "last_ingested_at = excluded.last_ingested_at",
                (file_path, sha256_hash, raw_token_estimate, utc_now_iso()),
            )

    def get_ingested_files(self) -> dict[str, dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM ingested_files").fetchall()
            return {r["file_path"]: dict(r) for r in rows}

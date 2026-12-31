"""SQLite-WAL State Store + Immutable Evidence Pack Exporter (JSONL + SHA-256)."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from reconciliation_agent.security import redact_secrets


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class KillSwitchEngagedError(RuntimeError):
    def __init__(self, mode: str, reason: str) -> None:
        self.mode = mode
        super().__init__(f"Reconciliation Agent halted by Kill Switch ({mode}): {reason}")


class ReconciliationStateDB:
    def __init__(self, db_path: Path, evidence_dir: Path) -> None:
        self.db_path = db_path
        self.evidence_dir = evidence_dir
        self._lock = threading.RLock()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.evidence_dir.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS system_control (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    kill_switch_mode TEXT NOT NULL DEFAULT 'ACTIVE',
                    reason TEXT NOT NULL DEFAULT 'Normal operations',
                    updated_by TEXT NOT NULL DEFAULT 'system',
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS recon_runs (
                    run_id TEXT PRIMARY KEY,
                    dataset_id TEXT NOT NULL,
                    parity_status TEXT NOT NULL,
                    root_cause_category TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    result_json TEXT NOT NULL,
                    evidence_path TEXT NOT NULL,
                    evidence_sha256 TEXT NOT NULL,
                    created_by TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS approvals (
                    approval_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    action_type TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    decided_by TEXT,
                    decision_note TEXT,
                    created_at TEXT NOT NULL,
                    decided_at TEXT
                );
                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    actor_id TEXT NOT NULL,
                    actor_role TEXT NOT NULL,
                    action TEXT NOT NULL,
                    target TEXT NOT NULL,
                    details_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            cur = conn.execute("SELECT COUNT(*) FROM system_control WHERE id = 1").fetchone()[0]
            if cur == 0:
                conn.execute(
                    "INSERT INTO system_control (id, kill_switch_mode, reason, updated_by, updated_at) VALUES (1, 'ACTIVE', 'Initialized', 'system', ?)",
                    (_utc_now(),),
                )

    def get_kill_switch(self) -> dict[str, Any]:
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT * FROM system_control WHERE id = 1").fetchone()
            return dict(row)

    def set_kill_switch(self, mode: str, actor_id: str, actor_role: str, reason: str) -> dict[str, Any]:
        with self._lock, self._conn() as conn:
            now = _utc_now()
            conn.execute(
                "UPDATE system_control SET kill_switch_mode=?, reason=?, updated_by=?, updated_at=? WHERE id=1",
                (mode, reason, actor_id, now),
            )
        self.record_audit(actor_id, actor_role, "KILL_SWITCH_SET", mode, {"reason": reason})
        return self.get_kill_switch()

    def assert_active(self) -> None:
        ks = self.get_kill_switch()
        if ks["kill_switch_mode"] == "KILL_ALL":
            raise KillSwitchEngagedError(ks["kill_switch_mode"], ks["reason"])

    def write_evidence_pack(self, run_id: str, trace: list[dict[str, Any]], result: dict[str, Any]) -> tuple[str, str]:
        pack_dir = self.evidence_dir / run_id
        pack_dir.mkdir(parents=True, exist_ok=True)
        jsonl_path = pack_dir / "evidence.jsonl"
        lines = [json.dumps(redact_secrets(ev), sort_keys=True) for ev in trace]
        lines.append(json.dumps({"event": "FINAL_RESULT", "data": redact_secrets(result)}, sort_keys=True))
        raw = "\n".join(lines) + "\n"
        jsonl_path.write_text(raw, encoding="utf-8")
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        (pack_dir / "evidence.sha256").write_text(digest, encoding="utf-8")
        return str(jsonl_path), digest

    def save_run(self, result: dict[str, Any], trace: list[dict[str, Any]], actor_id: str) -> dict[str, Any]:
        run_id = result["run_id"]
        ev_path, ev_hash = self.write_evidence_pack(run_id, trace, result)
        result["evidence_path"] = ev_path
        result["evidence_sha256"] = ev_hash
        with self._lock, self._conn() as conn:
            conn.execute(
                """INSERT INTO recon_runs
                (run_id, dataset_id, parity_status, root_cause_category, confidence, result_json, evidence_path, evidence_sha256, created_by, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    run_id,
                    result["dataset_id"],
                    result["parity_status"],
                    result["root_cause_category"],
                    float(result["confidence"]),
                    json.dumps(redact_secrets(result)),
                    ev_path,
                    ev_hash,
                    actor_id,
                    _utc_now(),
                ),
            )
        return result

    def list_runs(self, limit: int = 25) -> list[dict[str, Any]]:
        with self._lock, self._conn() as conn:
            rows = conn.execute(
                "SELECT run_id, dataset_id, parity_status, root_cause_category, confidence, evidence_sha256, created_by, created_at FROM recon_runs ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT result_json FROM recon_runs WHERE run_id = ?", (run_id,)).fetchone()
            return json.loads(row["result_json"]) if row else None

    def create_approval(self, run_id: str, action_type: str, summary: str, payload: dict[str, Any]) -> dict[str, Any]:
        aid = f"REC-APR-{uuid.uuid4().hex[:8].upper()}"
        now = _utc_now()
        with self._lock, self._conn() as conn:
            conn.execute(
                """INSERT INTO approvals (approval_id, run_id, action_type, summary, payload_json, status, created_at)
                VALUES (?, ?, ?, ?, ?, 'PENDING', ?)""",
                (aid, run_id, action_type, summary, json.dumps(redact_secrets(payload)), now),
            )
        return {"approval_id": aid, "run_id": run_id, "action_type": action_type, "summary": summary, "status": "PENDING", "created_at": now}

    def list_approvals(self, status: str | None = None) -> list[dict[str, Any]]:
        with self._lock, self._conn() as conn:
            if status:
                rows = conn.execute("SELECT * FROM approvals WHERE status=? ORDER BY created_at DESC", (status,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM approvals ORDER BY created_at DESC").fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["payload"] = json.loads(d.pop("payload_json"))
                out.append(d)
            return out

    def decide_approval(self, approval_id: str, decision: str, actor_id: str, actor_role: str, note: str) -> dict[str, Any]:
        if decision not in {"APPROVED", "REJECTED"}:
            raise ValueError("Decision must be APPROVED or REJECTED.")
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT * FROM approvals WHERE approval_id=?", (approval_id,)).fetchone()
            if not row:
                raise KeyError(f"Approval '{approval_id}' not found.")
            if row["status"] != "PENDING":
                raise ValueError(f"Approval '{approval_id}' is already {row['status']}.")
            now = _utc_now()
            conn.execute(
                "UPDATE approvals SET status=?, decided_by=?, decision_note=?, decided_at=? WHERE approval_id=?",
                (decision, actor_id, note, now, approval_id),
            )
        self.record_audit(actor_id, actor_role, f"APPROVAL_{decision}", approval_id, {"note": note, "run_id": row["run_id"]})
        with self._lock, self._conn() as conn:
            updated = dict(conn.execute("SELECT * FROM approvals WHERE approval_id=?", (approval_id,)).fetchone())
            updated["payload"] = json.loads(updated.pop("payload_json"))
            return updated

    def record_audit(self, actor_id: str, actor_role: str, action: str, target: str, details: dict[str, Any]) -> None:
        with self._lock, self._conn() as conn:
            conn.execute(
                "INSERT INTO audit_logs (actor_id, actor_role, action, target, details_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (actor_id, actor_role, action, target, json.dumps(redact_secrets(details)), _utc_now()),
            )

    def list_audit(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock, self._conn() as conn:
            rows = conn.execute("SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["details"] = json.loads(d.pop("details_json"))
                out.append(d)
            return out

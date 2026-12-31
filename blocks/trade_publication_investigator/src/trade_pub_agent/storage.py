"""SQLite-WAL State Store + Evidence Pack (JSONL + SHA-256) + HITL Escalation Ticket Approvals."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from trade_pub_agent.security import redact_secrets


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class KillSwitchEngagedError(RuntimeError):
    pass


class TradePubStateDB:
    def __init__(self, db_path: Path, evidence_dir: Path) -> None:
        self.db_path = db_path
        self.evidence_dir = evidence_dir
        self._lock = threading.RLock()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.evidence_dir.mkdir(parents=True, exist_ok=True)
        self._init()

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(str(self.db_path), timeout=15.0)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL;")
        return c

    def _init(self) -> None:
        with self._lock, self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS system_control (
                    id INTEGER PRIMARY KEY CHECK (id=1),
                    kill_switch_mode TEXT NOT NULL DEFAULT 'ACTIVE',
                    reason TEXT NOT NULL DEFAULT 'Normal',
                    updated_by TEXT NOT NULL DEFAULT 'system',
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS investigations (
                    investigation_id TEXT PRIMARY KEY,
                    entity_id TEXT NOT NULL,
                    root_cause TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    owning_team TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    evidence_sha256 TEXT NOT NULL,
                    created_by TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS approvals (
                    approval_id TEXT PRIMARY KEY,
                    investigation_id TEXT NOT NULL,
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
            if conn.execute("SELECT COUNT(*) FROM system_control").fetchone()[0] == 0:
                conn.execute("INSERT INTO system_control VALUES (1,'ACTIVE','Initialized','system',?)", (_utc_now(),))

    def get_kill_switch(self) -> dict[str, Any]:
        with self._lock, self._conn() as conn:
            return dict(conn.execute("SELECT * FROM system_control WHERE id=1").fetchone())

    def set_kill_switch(self, mode: str, actor_id: str, actor_role: str, reason: str) -> dict[str, Any]:
        with self._lock, self._conn() as conn:
            conn.execute(
                "UPDATE system_control SET kill_switch_mode=?, reason=?, updated_by=?, updated_at=? WHERE id=1",
                (mode, reason, actor_id, _utc_now()),
            )
        self.record_audit(actor_id, actor_role, "KILL_SWITCH_SET", mode, {"reason": reason})
        return self.get_kill_switch()

    def assert_active(self) -> None:
        ks = self.get_kill_switch()
        if ks["kill_switch_mode"] == "KILL_ALL":
            raise KillSwitchEngagedError(f"Halted by Kill Switch: {ks['reason']}")

    def save_investigation(self, result: dict[str, Any], checks: list[dict[str, Any]], actor_id: str) -> dict[str, Any]:
        inv_id = result["investigation_id"]
        pack_dir = self.evidence_dir / inv_id
        pack_dir.mkdir(parents=True, exist_ok=True)
        lines = [json.dumps(redact_secrets(ch), sort_keys=True) for ch in checks]
        lines.append(json.dumps({"event": "VERDICT", "data": redact_secrets(result)}, sort_keys=True))
        raw = "\n".join(lines) + "\n"
        ev_file = pack_dir / "evidence.jsonl"
        ev_file.write_text(raw, encoding="utf-8")
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        (pack_dir / "evidence.sha256").write_text(digest, encoding="utf-8")
        result["evidence_path"] = str(ev_file)
        result["evidence_sha256"] = digest
        with self._lock, self._conn() as conn:
            conn.execute(
                "INSERT INTO investigations VALUES (?,?,?,?,?,?,?,?,?)",
                (inv_id, result["entity_id"], result["root_cause"], float(result["confidence"]), result["owning_team"], json.dumps(redact_secrets(result)), digest, actor_id, _utc_now()),
            )
        return result

    def list_investigations(self, limit: int = 25) -> list[dict[str, Any]]:
        with self._lock, self._conn() as conn:
            rows = conn.execute(
                "SELECT investigation_id, entity_id, root_cause, confidence, owning_team, evidence_sha256, created_by, created_at FROM investigations ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_investigation(self, inv_id: str) -> dict[str, Any] | None:
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT result_json FROM investigations WHERE investigation_id=?", (inv_id,)).fetchone()
            return json.loads(row["result_json"]) if row else None

    def create_approval(self, inv_id: str, action_type: str, summary: str, payload: dict[str, Any]) -> dict[str, Any]:
        aid = f"PUB-APR-{uuid.uuid4().hex[:8].upper()}"
        now = _utc_now()
        with self._lock, self._conn() as conn:
            conn.execute(
                "INSERT INTO approvals VALUES (?,?,?,?,?,'PENDING',NULL,NULL,?,NULL)",
                (aid, inv_id, action_type, summary, json.dumps(redact_secrets(payload)), now),
            )
        return {"approval_id": aid, "investigation_id": inv_id, "action_type": action_type, "summary": summary, "status": "PENDING", "created_at": now}

    def list_approvals(self, status: str | None = None) -> list[dict[str, Any]]:
        with self._lock, self._conn() as conn:
            rows = (
                conn.execute("SELECT * FROM approvals WHERE status=? ORDER BY created_at DESC", (status,)).fetchall()
                if status
                else conn.execute("SELECT * FROM approvals ORDER BY created_at DESC").fetchall()
            )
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
                raise ValueError(f"Approval '{approval_id}' already decided ({row['status']}).")
            conn.execute(
                "UPDATE approvals SET status=?, decided_by=?, decision_note=?, decided_at=? WHERE approval_id=?",
                (decision, actor_id, note, _utc_now(), approval_id),
            )
        self.record_audit(actor_id, actor_role, f"TICKET_{decision}", approval_id, {"note": note})
        with self._lock, self._conn() as conn:
            d = dict(conn.execute("SELECT * FROM approvals WHERE approval_id=?", (approval_id,)).fetchone())
            d["payload"] = json.loads(d.pop("payload_json"))
            return d

    def record_audit(self, actor_id: str, actor_role: str, action: str, target: str, details: dict[str, Any]) -> None:
        with self._lock, self._conn() as conn:
            conn.execute(
                "INSERT INTO audit_logs (actor_id, actor_role, action, target, details_json, created_at) VALUES (?,?,?,?,?,?)",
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

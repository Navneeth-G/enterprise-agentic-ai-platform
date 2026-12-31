"""SQLite-WAL Incident Store with Alert Storm Deduplication, SHA-256 Evidence & Approvals."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from report_monitor.security import redact_secrets


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_iso() -> str:
    return _utc_now().isoformat()


class KillSwitchEngagedError(RuntimeError):
    pass


class MonitorStateDB:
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
                CREATE TABLE IF NOT EXISTS incidents (
                    incident_id TEXT PRIMARY KEY,
                    dedup_key TEXT NOT NULL,
                    report_id TEXT NOT NULL,
                    client_name TEXT NOT NULL,
                    failure_category TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    alert_count INTEGER NOT NULL DEFAULT 1,
                    status TEXT NOT NULL DEFAULT 'OPEN',
                    safe_to_blind_resend INTEGER NOT NULL DEFAULT 0,
                    result_json TEXT NOT NULL,
                    evidence_sha256 TEXT NOT NULL,
                    first_seen_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS approvals (
                    approval_id TEXT PRIMARY KEY,
                    incident_id TEXT NOT NULL,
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
                conn.execute("INSERT INTO system_control VALUES (1,'ACTIVE','Initialized','system',?)", (_utc_iso(),))

    def get_kill_switch(self) -> dict[str, Any]:
        with self._lock, self._conn() as conn:
            return dict(conn.execute("SELECT * FROM system_control WHERE id=1").fetchone())

    def set_kill_switch(self, mode: str, actor_id: str, actor_role: str, reason: str) -> dict[str, Any]:
        with self._lock, self._conn() as conn:
            conn.execute(
                "UPDATE system_control SET kill_switch_mode=?, reason=?, updated_by=?, updated_at=? WHERE id=1",
                (mode, reason, actor_id, _utc_iso()),
            )
        self.record_audit(actor_id, actor_role, "KILL_SWITCH_SET", mode, {"reason": reason})
        return self.get_kill_switch()

    def assert_active(self) -> None:
        ks = self.get_kill_switch()
        if ks["kill_switch_mode"] == "KILL_ALL":
            raise KillSwitchEngagedError(f"Halted by Kill Switch: {ks['reason']}")

    def find_recent_incident(self, dedup_key: str, window_minutes: int) -> dict[str, Any] | None:
        cutoff = (_utc_now() - timedelta(minutes=window_minutes)).isoformat()
        with self._lock, self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM incidents WHERE dedup_key=? AND status='OPEN' AND last_seen_at >= ? ORDER BY last_seen_at DESC LIMIT 1",
                (dedup_key, cutoff),
            ).fetchone()
            return dict(row) if row else None

    def bump_incident(self, incident_id: str) -> dict[str, Any]:
        now = _utc_iso()
        with self._lock, self._conn() as conn:
            conn.execute(
                "UPDATE incidents SET alert_count = alert_count + 1, last_seen_at=? WHERE incident_id=?",
                (now, incident_id),
            )
            row = conn.execute("SELECT * FROM incidents WHERE incident_id=?", (incident_id,)).fetchone()
            d = json.loads(row["result_json"])
            d["alert_count"] = row["alert_count"]
            d["deduplicated"] = True
            d["last_seen_at"] = now
            conn.execute("UPDATE incidents SET result_json=? WHERE incident_id=?", (json.dumps(d), incident_id))
            return d

    def create_incident(self, result: dict[str, Any], dedup_key: str) -> dict[str, Any]:
        inc_id = result["incident_id"]
        now = _utc_iso()
        result["first_seen_at"] = now
        result["last_seen_at"] = now
        result["alert_count"] = 1
        result["deduplicated"] = False
        pack_dir = self.evidence_dir / inc_id
        pack_dir.mkdir(parents=True, exist_ok=True)
        raw = json.dumps(redact_secrets(result), sort_keys=True) + "\n"
        ev_file = pack_dir / "evidence.jsonl"
        ev_file.write_text(raw, encoding="utf-8")
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        (pack_dir / "evidence.sha256").write_text(digest, encoding="utf-8")
        result["evidence_path"] = str(ev_file)
        result["evidence_sha256"] = digest
        with self._lock, self._conn() as conn:
            conn.execute(
                "INSERT INTO incidents VALUES (?,?,?,?,?,?,1,'OPEN',?,?,?,?,?)",
                (
                    inc_id,
                    dedup_key,
                    result["report_id"],
                    result["client_name"],
                    result["failure_category"],
                    result["severity"],
                    1 if result["safe_to_blind_resend"] else 0,
                    json.dumps(redact_secrets(result)),
                    digest,
                    now,
                    now,
                ),
            )
        return result

    def list_incidents(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock, self._conn() as conn:
            rows = conn.execute(
                "SELECT incident_id, report_id, client_name, failure_category, severity, alert_count, status, safe_to_blind_resend, evidence_sha256, first_seen_at, last_seen_at FROM incidents ORDER BY last_seen_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_incident(self, inc_id: str) -> dict[str, Any] | None:
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT result_json FROM incidents WHERE incident_id=?", (inc_id,)).fetchone()
            return json.loads(row["result_json"]) if row else None

    def create_approval(self, inc_id: str, action_type: str, summary: str, payload: dict[str, Any]) -> dict[str, Any]:
        aid = f"MON-APR-{uuid.uuid4().hex[:8].upper()}"
        now = _utc_iso()
        with self._lock, self._conn() as conn:
            conn.execute(
                "INSERT INTO approvals VALUES (?,?,?,?,?,'PENDING',NULL,NULL,?,NULL)",
                (aid, inc_id, action_type, summary, json.dumps(redact_secrets(payload)), now),
            )
        return {"approval_id": aid, "incident_id": inc_id, "action_type": action_type, "summary": summary, "status": "PENDING", "created_at": now}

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
                raise ValueError(f"Approval '{approval_id}' already {row['status']}.")
            conn.execute(
                "UPDATE approvals SET status=?, decided_by=?, decision_note=?, decided_at=? WHERE approval_id=?",
                (decision, actor_id, note, _utc_iso(), approval_id),
            )
            if decision == "APPROVED":
                conn.execute("UPDATE incidents SET status='MITIGATION_APPROVED' WHERE incident_id=?", (row["incident_id"],))
        self.record_audit(actor_id, actor_role, f"MITIGATION_{decision}", approval_id, {"note": note})
        with self._lock, self._conn() as conn:
            d = dict(conn.execute("SELECT * FROM approvals WHERE approval_id=?", (approval_id,)).fetchone())
            d["payload"] = json.loads(d.pop("payload_json"))
            return d

    def record_audit(self, actor_id: str, actor_role: str, action: str, target: str, details: dict[str, Any]) -> None:
        with self._lock, self._conn() as conn:
            conn.execute(
                "INSERT INTO audit_logs (actor_id, actor_role, action, target, details_json, created_at) VALUES (?,?,?,?,?,?)",
                (actor_id, actor_role, action, target, json.dumps(redact_secrets(details)), _utc_iso()),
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

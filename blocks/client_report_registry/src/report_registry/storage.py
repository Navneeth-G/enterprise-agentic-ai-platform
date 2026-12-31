"""SQLite-WAL Registry Store with Versioned Change History, Approval Gates & Rollback."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from report_registry.security import redact_secrets


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class KillSwitchEngagedError(RuntimeError):
    pass


SEED_REPORTS = [
    {
        "report_id": "RPT-OPS-CLIENT_ALPHA-1515",
        "client_name": "ClientAlpha",
        "report_name": "OPS STL Intraday Margin Report (ClientAlpha)",
        "format": "CSV",
        "frequency": "INTRADAY_DAILY",
        "schedule": "15:15 CST (suppression outside window)",
        "delivery_channels": ["EMAIL", "MFT", "FTP_ARCHIVE"],
        "source_objects": ["snowflake.VAULT.CORE_MARGIN_TRAN", "sqlserver.dbo.T_REPORT_SQL_TEMPLATE", "oracle.RPTDBO.RPT_WATERMARK_LOG"],
        "status": "ACTIVE",
        "owner_team": "Data Operations Reporting",
    },
    {
        "report_id": "RPT-OPS-ClientBeta-2145",
        "client_name": "ClientBeta",
        "report_name": "OPS STL Intraday Margin Report (ClientBeta CriteriaID 16)",
        "format": "CSV",
        "frequency": "INTRADAY_DAILY",
        "schedule": "21:45 CST",
        "delivery_channels": ["EMAIL", "FTP_ARCHIVE"],
        "source_objects": ["snowflake.VAULT.CORE_MARGIN_TRAN", "sqlserver.dbo.T_REPORT_SCHEDULE_CFG"],
        "status": "ACTIVE",
        "owner_team": "Data Operations Reporting",
    },
    {
        "report_id": "RPT-XYZ-WEEKLY-RISK",
        "client_name": "Client XYZ",
        "report_name": "Weekly Risk Summary Report",
        "format": "XLSX",
        "frequency": "WEEKLY",
        "schedule": "MON 06:00 UTC",
        "delivery_channels": ["EMAIL"],
        "source_objects": ["snowflake.VAULT.VW_STL_INTRADAY_MARGIN"],
        "status": "ACTIVE",
        "owner_team": "Client Risk Reporting",
    },
    {
        "report_id": "RPT-ABC-DAILY-POS",
        "client_name": "Client ABC",
        "report_name": "Daily Client Positions Extract",
        "format": "CSV",
        "frequency": "DAILY",
        "schedule": "07:00 UTC",
        "delivery_channels": ["MFT"],
        "source_objects": ["snowflake.VAULT.CLIENT_POSITIONS_V"],
        "status": "ACTIVE",
        "owner_team": "Positions Reporting Ops",
    },
    {
        "report_id": "RPT-LEGACY-QTR-HOLD",
        "client_name": "Legacy Asset Mgmt",
        "report_name": "Quarterly Holdings Pack",
        "format": "PDF",
        "frequency": "QUARTERLY",
        "schedule": "Q-END + 2 BD",
        "delivery_channels": ["EMAIL"],
        "source_objects": ["oracle.RPTDBO.CLIENT_POSITIONS"],
        "status": "PAUSED",
        "owner_team": "Legacy Reporting Support",
    },
]


class ReportRegistryDB:
    def __init__(self, db_path: Path, knowledge_base_url: str) -> None:
        self.db_path = db_path
        self.kb_url = knowledge_base_url
        self._lock = threading.RLock()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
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
                CREATE TABLE IF NOT EXISTS reports (
                    report_id TEXT PRIMARY KEY,
                    client_name TEXT NOT NULL,
                    report_name TEXT NOT NULL,
                    format TEXT NOT NULL,
                    frequency TEXT NOT NULL,
                    schedule TEXT NOT NULL,
                    delivery_channels_json TEXT NOT NULL,
                    source_objects_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    owner_team TEXT NOT NULL,
                    version INTEGER NOT NULL DEFAULT 1,
                    last_change_reason TEXT NOT NULL DEFAULT 'Initial baseline seed',
                    updated_by TEXT NOT NULL DEFAULT 'system',
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS report_history (
                    history_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    report_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    snapshot_json TEXT NOT NULL,
                    changed_by TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    changed_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS change_requests (
                    request_id TEXT PRIMARY KEY,
                    report_id TEXT NOT NULL,
                    change_type TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    proposed_json TEXT NOT NULL,
                    impact_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    requested_by TEXT NOT NULL,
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
            if conn.execute("SELECT COUNT(*) FROM reports").fetchone()[0] == 0:
                now = _utc_now()
                for r in SEED_REPORTS:
                    conn.execute(
                        "INSERT INTO reports VALUES (?,?,?,?,?,?,?,?,?,?,1,'Initial baseline seed','system',?)",
                        (
                            r["report_id"], r["client_name"], r["report_name"], r["format"], r["frequency"],
                            r["schedule"], json.dumps(r["delivery_channels"]), json.dumps(r["source_objects"]),
                            r["status"], r["owner_team"], now,
                        ),
                    )
                    conn.execute(
                        "INSERT INTO report_history (report_id, version, snapshot_json, changed_by, reason, changed_at) VALUES (?,1,?,'system','Initial baseline seed',?)",
                        (r["report_id"], json.dumps({**r, "version": 1}), now),
                    )

    def _row_to_report(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["delivery_channels"] = json.loads(d.pop("delivery_channels_json"))
        d["source_objects"] = json.loads(d.pop("source_objects_json"))
        return d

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

    def list_reports(self, client_name: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
        query = "SELECT * FROM reports WHERE 1=1"
        params: list[Any] = []
        if client_name:
            query += " AND LOWER(client_name) LIKE ?"
            params.append(f"%{client_name.lower()}%")
        if status:
            query += " AND UPPER(status) = ?"
            params.append(status.upper())
        query += " ORDER BY client_name, report_id"
        with self._lock, self._conn() as conn:
            return [self._row_to_report(r) for r in conn.execute(query, params).fetchall()]

    def get_report(self, report_id: str) -> dict[str, Any] | None:
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT * FROM reports WHERE report_id=?", (report_id,)).fetchone()
            return self._row_to_report(row) if row else None

    def get_history(self, report_id: str) -> list[dict[str, Any]]:
        with self._lock, self._conn() as conn:
            rows = conn.execute(
                "SELECT version, snapshot_json, changed_by, reason, changed_at FROM report_history WHERE report_id=? ORDER BY version DESC",
                (report_id,),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["snapshot"] = json.loads(d.pop("snapshot_json"))
                out.append(d)
            return out

    def _run_dry_impact_check(self, source_objects: list[str], client_name: str, report_id: str, change_type: str) -> dict[str, Any]:
        kb_online = False
        lineage_count = 0
        for obj in source_objects[:2]:
            try:
                r = httpx.post(f"{self.kb_url}/api/v1/context/lineage", json={"asset_name_or_id": obj, "hops": 1}, timeout=1.5)
                if r.status_code == 200:
                    kb_online = True
                    lineage_count += len(r.json().get("edges", []))
            except Exception:
                break
        existing = self.get_report(report_id)
        duplicate_warning = change_type == "ONBOARD_NEW" and existing is not None
        return {
            "kb_online": kb_online,
            "lineage_edges_checked": lineage_count,
            "duplicate_report_id_detected": duplicate_warning,
            "target_client": client_name,
            "dry_run_passed": not duplicate_warning,
        }

    def submit_change_request(
        self,
        report_id: str,
        change_type: str,
        reason: str,
        proposed_changes: dict[str, Any],
        actor_id: str,
        actor_role: str,
    ) -> dict[str, Any]:
        self.assert_active()
        ct = change_type.upper()
        if ct not in {"ONBOARD_NEW", "MODIFY", "PAUSE", "RESUME", "DISABLE"}:
            raise ValueError(f"Unsupported change_type '{change_type}'.")
        existing = self.get_report(report_id)
        if ct != "ONBOARD_NEW" and existing is None:
            raise KeyError(f"Report '{report_id}' not found in registry.")
        if ct == "ONBOARD_NEW" and existing is not None:
            raise ValueError(f"Report '{report_id}' already exists — use MODIFY instead.")

        src_objs = proposed_changes.get("source_objects") or (existing["source_objects"] if existing else [])
        client_name = proposed_changes.get("client_name") or (existing["client_name"] if existing else "Unknown")
        impact = self._run_dry_impact_check(src_objs, client_name, report_id, ct)

        req_id = f"REG-CHG-{uuid.uuid4().hex[:8].upper()}"
        now = _utc_now()
        with self._lock, self._conn() as conn:
            conn.execute(
                "INSERT INTO change_requests VALUES (?,?,?,?,?,?,'PENDING',?,NULL,NULL,?,NULL)",
                (req_id, report_id, ct, reason, json.dumps(redact_secrets(proposed_changes)), json.dumps(impact), actor_id, now),
            )
        self.record_audit(actor_id, actor_role, f"CHANGE_REQUEST_{ct}", report_id, {"request_id": req_id, "reason": reason})
        return {
            "request_id": req_id,
            "report_id": report_id,
            "change_type": ct,
            "reason": reason,
            "impact": impact,
            "status": "PENDING",
            "requested_by": actor_id,
            "created_at": now,
        }

    def list_change_requests(self, status: str | None = None) -> list[dict[str, Any]]:
        with self._lock, self._conn() as conn:
            rows = (
                conn.execute("SELECT * FROM change_requests WHERE status=? ORDER BY created_at DESC", (status,)).fetchall()
                if status
                else conn.execute("SELECT * FROM change_requests ORDER BY created_at DESC").fetchall()
            )
            out = []
            for r in rows:
                d = dict(r)
                d["proposed_changes"] = json.loads(d.pop("proposed_json"))
                d["impact"] = json.loads(d.pop("impact_json"))
                out.append(d)
            return out

    def decide_change_request(self, request_id: str, decision: str, actor_id: str, actor_role: str, note: str) -> dict[str, Any]:
        self.assert_active()
        if decision not in {"APPROVED", "REJECTED"}:
            raise ValueError("Decision must be APPROVED or REJECTED.")
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT * FROM change_requests WHERE request_id=?", (request_id,)).fetchone()
            if not row:
                raise KeyError(f"Change request '{request_id}' not found.")
            if row["status"] != "PENDING":
                raise ValueError(f"Change request '{request_id}' already decided ({row['status']}).")
            now = _utc_now()
            proposed = json.loads(row["proposed_json"])
            rid = row["report_id"]
            ct = row["change_type"]
            if decision == "APPROVED":
                existing_row = conn.execute("SELECT * FROM reports WHERE report_id=?", (rid,)).fetchone()
                if ct == "ONBOARD_NEW":
                    new_rep = {
                        "report_id": rid,
                        "client_name": proposed["client_name"],
                        "report_name": proposed.get("report_name", rid),
                        "format": proposed.get("format", "CSV"),
                        "frequency": proposed.get("frequency", "DAILY"),
                        "schedule": proposed.get("schedule", "TBD"),
                        "delivery_channels": proposed.get("delivery_channels", ["EMAIL"]),
                        "source_objects": proposed.get("source_objects", []),
                        "status": "ACTIVE",
                        "owner_team": proposed.get("owner_team", "DataPlatform Reporting"),
                        "version": 1,
                    }
                    conn.execute(
                        "INSERT INTO reports VALUES (?,?,?,?,?,?,?,?,?,?,1,?,?,?)",
                        (
                            rid, new_rep["client_name"], new_rep["report_name"], new_rep["format"], new_rep["frequency"],
                            new_rep["schedule"], json.dumps(new_rep["delivery_channels"]), json.dumps(new_rep["source_objects"]),
                            "ACTIVE", new_rep["owner_team"], row["reason"], actor_id, now,
                        ),
                    )
                    conn.execute(
                        "INSERT INTO report_history (report_id, version, snapshot_json, changed_by, reason, changed_at) VALUES (?,1,?,?,?,?)",
                        (rid, json.dumps(new_rep), actor_id, row["reason"], now),
                    )
                else:
                    cur = self._row_to_report(existing_row)
                    new_ver = cur["version"] + 1
                    status_map = {"PAUSE": "PAUSED", "RESUME": "ACTIVE", "DISABLE": "DISABLED"}
                    new_status = status_map.get(ct, cur["status"])
                    updated = {
                        **cur,
                        **{k: v for k, v in proposed.items() if k in {"report_name", "format", "frequency", "schedule", "delivery_channels", "source_objects", "owner_team"}},
                        "status": new_status,
                        "version": new_ver,
                    }
                    conn.execute(
                        """UPDATE reports SET report_name=?, format=?, frequency=?, schedule=?,
                        delivery_channels_json=?, source_objects_json=?, status=?, owner_team=?,
                        version=?, last_change_reason=?, updated_by=?, updated_at=? WHERE report_id=?""",
                        (
                            updated["report_name"], updated["format"], updated["frequency"], updated["schedule"],
                            json.dumps(updated["delivery_channels"]), json.dumps(updated["source_objects"]),
                            updated["status"], updated["owner_team"], new_ver, row["reason"], actor_id, now, rid,
                        ),
                    )
                    conn.execute(
                        "INSERT INTO report_history (report_id, version, snapshot_json, changed_by, reason, changed_at) VALUES (?,?,?,?,?,?)",
                        (rid, new_ver, json.dumps(updated), actor_id, row["reason"], now),
                    )
            conn.execute(
                "UPDATE change_requests SET status=?, decided_by=?, decision_note=?, decided_at=? WHERE request_id=?",
                (decision, actor_id, note, now, request_id),
            )
        self.record_audit(actor_id, actor_role, f"CHANGE_{decision}", request_id, {"report_id": row["report_id"], "type": row["change_type"], "note": note})
        return {"request_id": request_id, "status": decision, "report": self.get_report(row["report_id"])}

    def rollback_report(self, report_id: str, target_version: int, actor_id: str, actor_role: str, reason: str) -> dict[str, Any]:
        self.assert_active()
        with self._lock, self._conn() as conn:
            hist = conn.execute(
                "SELECT snapshot_json FROM report_history WHERE report_id=? AND version=?",
                (report_id, target_version),
            ).fetchone()
            if not hist:
                raise KeyError(f"Version {target_version} not found for '{report_id}'.")
            cur_row = conn.execute("SELECT version FROM reports WHERE report_id=?", (report_id,)).fetchone()
            if not cur_row:
                raise KeyError(f"Report '{report_id}' not found.")
            snap = json.loads(hist["snapshot_json"])
            new_ver = cur_row["version"] + 1
            now = _utc_now()
            snap["version"] = new_ver
            conn.execute(
                """UPDATE reports SET report_name=?, format=?, frequency=?, schedule=?,
                delivery_channels_json=?, source_objects_json=?, status=?, owner_team=?,
                version=?, last_change_reason=?, updated_by=?, updated_at=? WHERE report_id=?""",
                (
                    snap["report_name"], snap["format"], snap["frequency"], snap["schedule"],
                    json.dumps(snap["delivery_channels"]), json.dumps(snap["source_objects"]),
                    snap["status"], snap["owner_team"], new_ver, f"Rollback to v{target_version}: {reason}", actor_id, now, report_id,
                ),
            )
            conn.execute(
                "INSERT INTO report_history (report_id, version, snapshot_json, changed_by, reason, changed_at) VALUES (?,?,?,?,?,?)",
                (report_id, new_ver, json.dumps(snap), actor_id, f"Rollback to v{target_version}: {reason}", now),
            )
        self.record_audit(actor_id, actor_role, "REPORT_ROLLBACK", report_id, {"target_version": target_version, "new_version": new_ver})
        return self.get_report(report_id) or {}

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

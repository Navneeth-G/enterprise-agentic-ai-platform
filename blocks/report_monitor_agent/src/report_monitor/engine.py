"""Diagnostic Failure-Matrix Engine grounded in DataPlatform synthetic_demo_runbook.md + Alert Deduplication."""

from __future__ import annotations

import hashlib
import uuid
from typing import Any

import httpx

from report_monitor.config import Settings
from report_monitor.security import ActorContext, assert_safe_text
from report_monitor.storage import MonitorStateDB

# Grounded directly in raw_files/synthetic_demo_runbook.md Section 8 Failure Matrix
FAILURE_MATRIX: list[tuple[str, list[str], dict[str, Any]]] = [
    (
        "WATERMARK_ROTATION_FAILURE",
        ["watermark", "did not rotate", "rpt_watermark_log", "old window", "reportendtime"],
        {
            "severity": "HIGH",
            "owning_team": "DataPlatform Reporting & Oracle DBA",
            "safe_to_blind_resend": False,
            "first_checks": [
                "Inspect Oracle RPTDBO.RPT_WATERMARK_LOG REPORTSTARTTIME/REPORTENDTIME",
                "Verify whether FTP/ARCHIVE already delivered the previous file before any rerun",
            ],
            "recommended_action": "Pause automated rerun. Reconcile delivered file hash against Oracle watermark, then request approved watermark correction.",
        },
    ),
    (
        "MIDNIGHT_FALLBACK_OVERLAP",
        ["midnight fallback", "oracle unavailable", "window unexpectedly large", "overlapping"],
        {
            "severity": "HIGH",
            "owning_team": "DataPlatform Reporting & Operations",
            "safe_to_blind_resend": False,
            "first_checks": [
                "Check Oracle connectivity logs during run timestamp",
                "Confirm whether concurrent manual + automated runs overlapped",
            ],
            "recommended_action": "HOLD unsafe rerun immediately. Validate exact watermark bounds and deduplicate against prior delivered files.",
        },
    ),
    (
        "DUPLICATE_TRANSACTIONS_REPLAY",
        ["duplicate", "repeated margin", "vault_load_timestamp_utc", "replay", "tkey"],
        {
            "severity": "HIGH",
            "owning_team": "Snowflake EDGE & Enterprise Data Support",
            "safe_to_blind_resend": False,
            "first_checks": [
                "Compare TKEY, side, VERSION, VALID_FROM, and VAULT_LOAD_TIMESTAMP_UTC",
                "Distinguish upstream Snowflake reload vs genuine amendment",
            ],
            "recommended_action": "Capture affected TKEY list and prior delivery timestamps; escalate to Snowflake upstream before re-issuing.",
        },
    ),
    (
        "FILE_UNREADABLE_ENCODING",
        ["unreadable", "garbage", "ascii", "binary", "corrupt"],
        {
            "severity": "MEDIUM",
            "owning_team": "Transmission / Mainframe FTP Support",
            "safe_to_blind_resend": False,
            "first_checks": [
                "Compare ASCII vs binary transfer mode and exact byte length",
                "Preserve original generated CSV before changing any FTP config",
            ],
            "recommended_action": "Do not change shared FTP mode ad hoc; validate downstream impact and approve controlled retransmission.",
        },
    ),
    (
        "PARTIAL_CHANNEL_SUCCESS",
        ["partial", "email succeeded", "mft succeeded", "ftp failed", "arc_batch failed"],
        {
            "severity": "HIGH",
            "owning_team": "Transmission & Client Delivery Ops",
            "safe_to_blind_resend": False,
            "first_checks": [
                "Check Email, MFT share, and FTP/ARCHIVE delivery results individually",
                "Do not assume client received file because one channel reported Delivered",
            ],
            "recommended_action": "Retry ONLY the failed delivery channel after confirming destination receipt status and obtaining approval.",
        },
    ),
    (
        "FILE_GENERATED_NOT_RECEIVED",
        ["not received", "missing report", "didn't get", "client asked", "generated", "no receipt"],
        {
            "severity": "HIGH",
            "owning_team": "Transmission & Client Support",
            "safe_to_blind_resend": False,
            "first_checks": [
                "Verify local CSV creation timestamp and row count",
                "Inspect FTP/ARCHIVE transmission log and destination path",
            ],
            "recommended_action": "Check client ingestion confirmation before resending to prevent duplicate deliveries.",
        },
    ),
    (
        "FILE_NOT_GENERATED",
        ["not generated", "source table loaded late", "edge refresh", "airflow failed", "control-m failed", "dbt failed", "late load"],
        {
            "severity": "HIGH",
            "owning_team": "Data Pipeline / Airflow & Snowflake Ops",
            "safe_to_blind_resend": False,
            "first_checks": [
                "Check VAULT refresh health and PROD release calendar",
                "Verify SQL Server T_REPORT_SQL_TEMPLATE and Snowflake execution logs",
            ],
            "recommended_action": "Wait for source data readiness, verify CriteriaID window, and submit human-approved report rerun.",
        },
    ),
]


class ReportMonitorEngine:
    def __init__(self, settings: Settings, state_db: MonitorStateDB) -> None:
        self.settings = settings
        self.state_db = state_db

    def _classify(self, message: str) -> tuple[str, dict[str, Any]]:
        low = message.lower()
        for category, keywords, meta in FAILURE_MATRIX:
            if any(kw in low for kw in keywords):
                return category, meta
        return (
            "UNCLASSIFIED_ALERT",
            {
                "severity": "MEDIUM",
                "owning_team": "DataPlatform Production Support L2",
                "safe_to_blind_resend": False,
                "first_checks": ["Inspect scheduler log, source freshness, and delivery ledger manually."],
                "recommended_action": "Escalate to on-call engineer; do not blindly resend.",
            },
        )

    def _check_kb_runbook(self, category: str) -> bool:
        try:
            r = httpx.post(
                f"{self.settings.knowledge_base_url}/api/v1/context/discover-assets",
                json={"intent": f"report failure {category}", "top_k": 2},
                timeout=1.5,
            )
            return r.status_code == 200
        except Exception:
            return False

    def ingest_alert(
        self,
        report_id: str,
        client_name: str,
        source_system: str,
        message: str,
        actor: ActorContext,
    ) -> dict[str, Any]:
        self.state_db.assert_active()
        assert_safe_text(message)
        assert_safe_text(report_id)

        category, meta = self._classify(message)
        dedup_key = hashlib.sha256(f"{report_id.upper()}|{client_name.upper()}|{category}".encode()).hexdigest()[:16]

        # Alert storm deduplication
        existing = self.state_db.find_recent_incident(dedup_key, self.settings.dedup_window_minutes)
        if existing:
            bumped = self.state_db.bump_incident(existing["incident_id"])
            self.state_db.record_audit(
                actor.actor_id,
                actor.role.value,
                "ALERT_DEDUPLICATED",
                existing["incident_id"],
                {"alert_count": bumped["alert_count"], "source_system": source_system},
            )
            return bumped

        inc_id = f"INC-{uuid.uuid4().hex[:8].upper()}"
        kb_online = self._check_kb_runbook(category)

        approval = self.state_db.create_approval(
            inc_id=inc_id,
            action_type="APPROVE_SAFE_RECOVERY_OR_RERUN",
            summary=f"[{client_name} / {report_id}] {category}: approve recovery checklist (NO blind resend)",
            payload={
                "report_id": report_id,
                "client_name": client_name,
                "failure_category": category,
                "recommended_action": meta["recommended_action"],
                "owning_team": meta["owning_team"],
            },
        )

        result: dict[str, Any] = {
            "incident_id": inc_id,
            "dedup_key": dedup_key,
            "report_id": report_id,
            "client_name": client_name,
            "source_system": source_system,
            "raw_message": message,
            "failure_category": category,
            "severity": meta["severity"],
            "owning_team": meta["owning_team"],
            "safe_to_blind_resend": meta["safe_to_blind_resend"],
            "first_checks": meta["first_checks"],
            "recommended_action": meta["recommended_action"],
            "kb_runbook_consulted": kb_online,
            "approval_ticket": approval,
        }
        saved = self.state_db.create_incident(result, dedup_key)
        self.state_db.record_audit(
            actor.actor_id,
            actor.role.value,
            "INCIDENT_OPENED",
            inc_id,
            {"report_id": report_id, "client": client_name, "category": category},
        )
        return saved

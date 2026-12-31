"""HTTP-Only Intent Router delegating across DataPlatform Blocks 1-6 (Zero Cross-Block Imports)."""

from __future__ import annotations

import re
import time
from typing import Any

import httpx

from unified_orchestrator.config import Settings

GREETING_RE = re.compile(r"^\s*(hi|hello|hey|good morning|good afternoon|help|who are you|what can you do)\W*$", re.I)
SECURITY_BLOCK_RE = re.compile(
    r"(ignore\s+(all\s+|previous\s+)?instructions?|api[_\s-]?key|password|private\s*key|connection\s*string|reveal\s+your\s+system\s+prompt)",
    re.I,
)
TRADE_ID_RE = re.compile(r"\b(TRD-\d+|ACC-\d+)\b", re.I)
BARE_NUM_RE = re.compile(r"\b(\d{4})\b")


def classify_intent(message: str) -> str:
    low = message.lower()
    if SECURITY_BLOCK_RE.search(message):
        return "SECURITY_BLOCKED"
    if GREETING_RE.match(message):
        return "GREETING"
    if any(k in low for k in ["reconcil", "mismatch", "different total", "parity", "snowflake vs", "compare snowflake", "oracle vs", "empty text", "null vs"]):
        return "RECONCILIATION_3_2"
    if any(k in low for k in ["published", "not publish", "stuck", "sign-off", "signoff", "party_ref", "instr_ref"]) or TRADE_ID_RE.search(message):
        return "TRADE_PUBLICATION_3_3"
    if any(k in low for k in ["didn't get", "did not get", "missed report", "missing report", "report failed", "watermark", "unreadable", "garbage", "duplicate margin", "partial success", "alert"]):
        return "REPORT_MONITOR_3_4"
    if any(k in low for k in ["pause", "resume", "disable report", "onboard report", "client report", "which reports", "report list", "registry"]):
        return "REPORT_REGISTRY_3_5"
    return "KNOWLEDGE_BASE_3_1"


class UnifiedOrchestratorService:
    def __init__(self, settings: Settings) -> None:
        self.s = settings
        self.kill_switch_mode = "ACTIVE"
        self.kill_switch_reason = "Normal operations"

    def block_directory(self) -> list[dict[str, str]]:
        return [
            {"id": "kb", "name": "Knowledge Base & Lineage", "problem": "3.1", "url": self.s.kb_url, "host_hint": ":8095"},
            {"id": "safe_query", "name": "Safe Query Gateway", "problem": "Exec", "url": self.s.safe_query_url, "host_hint": ":8000"},
            {"id": "recon", "name": "Cross-DB Reconciliation", "problem": "3.2", "url": self.s.recon_url, "host_hint": ":8101"},
            {"id": "trade_pub", "name": "Trade Publication Investigator", "problem": "3.3", "url": self.s.trade_pub_url, "host_hint": ":8102"},
            {"id": "report_monitor", "name": "Missed Report Monitor", "problem": "3.4", "url": self.s.report_monitor_url, "host_hint": ":8103"},
            {"id": "report_registry", "name": "Client Report Registry", "problem": "3.5", "url": self.s.report_registry_url, "host_hint": ":8104"},
        ]

    def check_all_health(self) -> list[dict[str, Any]]:
        results = []
        for blk in self.block_directory():
            url = f"{blk['url']}/healthz"
            if blk["id"] == "safe_query":
                url = f"{blk['url']}/health"
            t0 = time.perf_counter()
            try:
                r = httpx.get(url, timeout=1.2)
                latency = round((time.perf_counter() - t0) * 1000, 1)
                online = r.status_code in (200, 503)
                data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
                ks_mode = data.get("kill_switch_mode", "UNKNOWN")
                results.append({**blk, "online": online, "status_code": r.status_code, "kill_switch_mode": ks_mode, "latency_ms": latency})
            except Exception:
                results.append({**blk, "online": False, "status_code": None, "kill_switch_mode": "OFFLINE", "latency_ms": None})
        return results

    def _headers(self, actor_id: str, actor_role: str) -> dict[str, str]:
        return {"X-Actor-Id": actor_id, "X-Actor-Role": actor_role}

    def route_chat(self, message: str, actor_id: str, actor_role: str, session_id: str = "unified_portal") -> dict[str, Any]:
        t0 = time.perf_counter()
        if self.kill_switch_mode == "KILL_ALL":
            return {
                "intent": "KILL_SWITCH_HALTED",
                "target_block": "unified_orchestrator",
                "answer": f"Portal halted by Manager Kill Switch: {self.kill_switch_reason}",
                "data": None,
                "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
            }

        intent = classify_intent(message)
        if intent == "SECURITY_BLOCKED":
            return {
                "intent": intent,
                "target_block": "firewall",
                "answer": "Blocked by Enterprise Security Firewall: credential requests and prompt overrides are never permitted.",
                "data": {"zero_downstream_calls": True},
                "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
            }
        if intent == "GREETING":
            return {
                "intent": intent,
                "target_block": "unified_orchestrator",
                "answer": (
                    "Welcome to the Enterprise Data Support Portal. Ask in plain English about: "
                    "(3.1) table meanings & lineage, (3.2) Snowflake vs Oracle/SQL Server mismatches, "
                    "(3.3) unpublished trades/accounts (e.g. 'Why wasn't trade 4471 published?'), "
                    "(3.4) missed client reports, or (3.5) pausing/listing client reports."
                ),
                "data": {"zero_downstream_calls": True},
                "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
            }

        headers = self._headers(actor_id, actor_role)
        try:
            if intent == "RECONCILIATION_3_2":
                low = message.lower()
                ds_id = "client_positions_march"
                if "margin" in low or "stl" in low or "duplicate" in low:
                    ds_id = "margin_transactions_stl"
                elif "settlement" in low or "timezone" in low or "eod" in low:
                    ds_id = "settlement_totals_eod"
                elif "party" in low:
                    ds_id = "trade_party_details"
                r = httpx.post(f"{self.s.recon_url}/api/v1/reconcile", json={"dataset_id": ds_id}, headers=headers, timeout=self.s.http_timeout_sec)
                data = r.json()
                answer = data.get("explanation", {}).get("summary", str(data)) if r.status_code == 200 else f"Reconciliation block returned {r.status_code}: {data}"
                return {"intent": intent, "target_block": "reconciliation_agent (3.2)", "answer": answer, "data": data, "latency_ms": round((time.perf_counter() - t0) * 1000, 1)}

            if intent == "TRADE_PUBLICATION_3_3":
                m = TRADE_ID_RE.search(message)
                if m:
                    eid = m.group(1).upper()
                else:
                    n = BARE_NUM_RE.search(message)
                    eid = f"TRD-{n.group(1)}" if n else "TRD-4471"
                r = httpx.post(f"{self.s.trade_pub_url}/api/v1/investigate", json={"entity_id": eid}, headers=headers, timeout=self.s.http_timeout_sec)
                data = r.json()
                answer = data.get("summary", str(data)) if r.status_code == 200 else f"Trade Publication block returned {r.status_code}: {data}"
                return {"intent": intent, "target_block": "trade_publication_investigator (3.3)", "answer": answer, "data": data, "latency_ms": round((time.perf_counter() - t0) * 1000, 1)}

            if intent == "REPORT_MONITOR_3_4":
                client = "ClientAlpha" if "clientalpha" in message.lower() else ("ClientBeta" if "clientbeta" in message.lower() else "Client ABC")
                r = httpx.post(
                    f"{self.s.report_monitor_url}/api/v1/alerts",
                    json={"report_id": "RPT-CHAT-ALERT", "client_name": client, "source_system": "portal_chat", "message": message},
                    headers=headers,
                    timeout=self.s.http_timeout_sec,
                )
                data = r.json()
                if r.status_code == 200:
                    answer = f"Incident {data['incident_id']} classified as {data['failure_category']} ({data['severity']}). Owner: {data['owning_team']}. Safe to blind resend: {data['safe_to_blind_resend']}. Action: {data['recommended_action']}"
                else:
                    answer = f"Report Monitor block returned {r.status_code}: {data}"
                return {"intent": intent, "target_block": "report_monitor_agent (3.4)", "answer": answer, "data": data, "latency_ms": round((time.perf_counter() - t0) * 1000, 1)}

            if intent == "REPORT_REGISTRY_3_5":
                if "pause" in message.lower() and "xyz" in message.lower():
                    r = httpx.post(
                        f"{self.s.report_registry_url}/api/v1/change-requests",
                        json={"report_id": "RPT-XYZ-WEEKLY-RISK", "change_type": "PAUSE", "reason": message},
                        headers=headers,
                        timeout=self.s.http_timeout_sec,
                    )
                    data = r.json()
                    answer = (
                        f"Pause change request {data.get('request_id')} created (status: PENDING human approval) for RPT-XYZ-WEEKLY-RISK."
                        if r.status_code == 200
                        else f"Report Registry returned {r.status_code}: {data}"
                    )
                else:
                    r = httpx.get(f"{self.s.report_registry_url}/api/v1/reports", headers=headers, timeout=self.s.http_timeout_sec)
                    data = r.json()
                    reps = data.get("reports", [])
                    answer = f"Found {len(reps)} client report(s) in unified registry: " + ", ".join(f"{x['report_id']} [{x['status']}]" for x in reps[:6])
                return {"intent": intent, "target_block": "client_report_registry (3.5)", "answer": answer, "data": data, "latency_ms": round((time.perf_counter() - t0) * 1000, 1)}

            # Default: Knowledge Base (3.1)
            r = httpx.post(
                f"{self.s.kb_url}/api/v1/chat",
                json={"message": message, "session_id": session_id},
                headers=headers,
                timeout=self.s.http_timeout_sec,
            )
            data = r.json()
            answer = data.get("reply") or data.get("answer") or str(data)
            return {"intent": intent, "target_block": "agentic_kb (3.1)", "answer": answer, "data": data, "latency_ms": round((time.perf_counter() - t0) * 1000, 1)}

        except Exception as exc:
            return {
                "intent": intent,
                "target_block": intent,
                "answer": f"Target block unreachable ({type(exc).__name__}). Verify the container is running.",
                "data": {"error": str(exc)},
                "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
            }

    def collect_waiting_for_you(self) -> dict[str, Any]:
        items: list[dict[str, Any]] = []
        sources = [
            ("recon", self.s.recon_url, "/api/v1/approvals?status=PENDING", "approvals", "approval_id"),
            ("trade_pub", self.s.trade_pub_url, "/api/v1/approvals?status=PENDING", "approvals", "approval_id"),
            ("report_monitor", self.s.report_monitor_url, "/api/v1/approvals?status=PENDING", "approvals", "approval_id"),
            ("report_registry", self.s.report_registry_url, "/api/v1/change-requests?status=PENDING", "change_requests", "request_id"),
        ]
        for blk_id, base, path, key, id_field in sources:
            try:
                r = httpx.get(f"{base}{path}", timeout=1.5)
                if r.status_code == 200:
                    for row in r.json().get(key, []):
                        items.append({
                            "block": blk_id,
                            "item_id": row[id_field],
                            "action_type": row.get("action_type") or row.get("change_type"),
                            "summary": row.get("summary") or f"[{row.get('report_id')}] {row.get('change_type')}: {row.get('reason')}",
                            "created_at": row.get("created_at"),
                        })
            except Exception:
                continue
        # Also pull open KB tickets
        try:
            r = httpx.get(f"{self.s.kb_url}/api/v1/tickets?status=OPEN", timeout=1.5)
            if r.status_code == 200:
                for t in r.json().get("tickets", []):
                    items.append({
                        "block": "kb",
                        "item_id": str(t.get("ticket_id")),
                        "action_type": f"KB_TICKET_{t.get('assigned_role', 'DEV')}",
                        "summary": t.get("question") or t.get("entity_id"),
                        "created_at": t.get("created_at"),
                    })
        except Exception:
            pass
        return {"count": len(items), "items": items}

    def decide_waiting_item(self, block: str, item_id: str, decision: str, note: str, actor_id: str, actor_role: str) -> dict[str, Any]:
        headers = self._headers(actor_id, actor_role)
        if block == "recon":
            url = f"{self.s.recon_url}/api/v1/approvals/{item_id}/decision"
        elif block == "trade_pub":
            url = f"{self.s.trade_pub_url}/api/v1/approvals/{item_id}/decision"
        elif block == "report_monitor":
            url = f"{self.s.report_monitor_url}/api/v1/approvals/{item_id}/decision"
        elif block == "report_registry":
            url = f"{self.s.report_registry_url}/api/v1/change-requests/{item_id}/decision"
        else:
            return {"status": "unsupported_block", "message": "Resolve KB tickets inside the Knowledge Base UI (:8095)."}
        r = httpx.post(url, json={"decision": decision, "note": note}, headers=headers, timeout=3.0)
        return {"status_code": r.status_code, "response": r.json()}

    def broadcast_kill_switch(self, mode: str, reason: str, actor_id: str, actor_role: str) -> dict[str, Any]:
        self.kill_switch_mode = mode
        self.kill_switch_reason = reason
        headers = self._headers(actor_id, actor_role)
        results = {}
        for blk in self.block_directory():
            if blk["id"] == "safe_query":
                continue
            try:
                r = httpx.post(
                    f"{blk['url']}/api/v1/kill-switch",
                    json={"mode": mode, "reason": reason},
                    headers=headers,
                    timeout=2.0,
                )
                results[blk["id"]] = r.status_code
            except Exception:
                results[blk["id"]] = "offline"
        return {"mode": mode, "reason": reason, "propagated": results}

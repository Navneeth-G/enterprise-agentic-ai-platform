"""Pluggable Investigation Data Port & HTTP Knowledge Base Adapter."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

import httpx

from trade_pub_agent.config import Settings

# Seeded operational cases covering every failure stage from Use Case 3.3
MOCK_CASES: dict[str, dict[str, Any]] = {
    "TRD-4471": {
        "entity_id": "TRD-4471",
        "entity_type": "trade",
        "client": "ClientAlpha",
        "arrival": {"arrived": True, "source_table": "snowflake.VAULT.CORE_MARGIN_TRAN", "arrived_at": "2026-12-14T08:12:00Z"},
        "workflow": {"status": "PASSED", "stage": "PRE_PUBLISH_GATE", "error": None},
        "eligibility": {"eligible": True, "rule_checked": "RULE_DERIV_PUB_V3", "reason": "All mandatory fields valid"},
        "sign_offs": {"complete": False, "pending_from": "DERIV Trading Desk Approver", "requested_at": "2026-12-14T08:15:00Z"},
        "reference_data": {"party_ref_ok": True, "instr_ref_ok": True, "missing_keys": []},
        "publication_log": {"published": False, "last_attempt": None, "downstream_ack": False},
        "owning_team": "Trading Desk Sign-Off Operations",
    },
    "TRD-8820": {
        "entity_id": "TRD-8820",
        "entity_type": "trade",
        "client": "ClientBeta",
        "arrival": {"arrived": True, "source_table": "oracle.RPTDBO.TRADE_FEED", "arrived_at": "2026-12-14T09:00:00Z"},
        "workflow": {"status": "BLOCKED", "stage": "REF_DATA_ENRICHMENT", "error": "MISSING_PARTY_REF_ENTITY"},
        "eligibility": {"eligible": True, "rule_checked": "RULE_DERIV_PUB_V3", "reason": "Eligible pending reference enrichment"},
        "sign_offs": {"complete": True, "pending_from": None, "requested_at": "2026-12-14T09:01:00Z"},
        "reference_data": {"party_ref_ok": False, "instr_ref_ok": True, "missing_keys": ["PARTY_REF:COUNTERPARTY_99812"]},
        "publication_log": {"published": False, "last_attempt": "2026-12-14T09:05:00Z", "downstream_ack": False},
        "owning_team": "Reference Data (PARTY_REF/INSTR_REF) Engineering",
    },
    "TRD-9104": {
        "entity_id": "TRD-9104",
        "entity_type": "trade",
        "client": "OPS",
        "arrival": {"arrived": True, "source_table": "sqlserver.dbo.TRADE_STAGE", "arrived_at": "2026-12-14T10:20:00Z"},
        "workflow": {"status": "FAILED", "stage": "SCHEMA_VALIDATION", "error": "INVALID_CURRENCY_CODE: 'ZZZ'"},
        "eligibility": {"eligible": True, "rule_checked": "RULE_FX_VALID", "reason": "Pending validation fix"},
        "sign_offs": {"complete": True, "pending_from": None, "requested_at": None},
        "reference_data": {"party_ref_ok": True, "instr_ref_ok": True, "missing_keys": []},
        "publication_log": {"published": False, "last_attempt": None, "downstream_ack": False},
        "owning_team": "DataPlatform Core ETL & Workflow Support",
    },
    "TRD-7712": {
        "entity_id": "TRD-7712",
        "entity_type": "trade",
        "client": "ClientAlpha",
        "arrival": {"arrived": True, "source_table": "snowflake.VAULT.CORE_MARGIN_TRAN", "arrived_at": "2026-12-14T11:02:00Z"},
        "workflow": {"status": "PASSED", "stage": "ELIGIBILITY_FILTER", "error": None},
        "eligibility": {"eligible": False, "rule_checked": "RULE_EXCLUDE_INTERNAL_SWEEP", "reason": "Internal cash sweep account excluded from external publish"},
        "sign_offs": {"complete": True, "pending_from": None, "requested_at": None},
        "reference_data": {"party_ref_ok": True, "instr_ref_ok": True, "missing_keys": []},
        "publication_log": {"published": False, "last_attempt": None, "downstream_ack": False},
        "owning_team": "Business Rules & Client Reporting Governance",
    },
    "ACC-3310": {
        "entity_id": "ACC-3310",
        "entity_type": "account",
        "client": "ABC Capital",
        "arrival": {"arrived": False, "source_table": "oracle.RPTDBO.ACCOUNT_MASTER", "arrived_at": None},
        "workflow": {"status": "WAITING_UPSTREAM", "stage": "INGESTION", "error": "UPSTREAM_FEED_NOT_RECEIVED"},
        "eligibility": None,
        "sign_offs": None,
        "reference_data": None,
        "publication_log": {"published": False, "last_attempt": None, "downstream_ack": False},
        "owning_team": "Upstream Ingestion & Integration Support",
    },
    "TRD-5500": {
        "entity_id": "TRD-5500",
        "entity_type": "trade",
        "client": "ClientBeta",
        "arrival": {"arrived": True, "source_table": "snowflake.VAULT.CORE_MARGIN_TRAN", "arrived_at": "2026-12-14T07:40:00Z"},
        "workflow": {"status": "PASSED", "stage": "COMPLETE", "error": None},
        "eligibility": {"eligible": True, "rule_checked": "RULE_DERIV_PUB_V3", "reason": "All rules passed"},
        "sign_offs": {"complete": True, "pending_from": None, "requested_at": "2026-12-14T07:42:00Z"},
        "reference_data": {"party_ref_ok": True, "instr_ref_ok": True, "missing_keys": []},
        "publication_log": {"published": True, "last_attempt": "2026-12-14T07:45:00Z", "downstream_ack": True},
        "owning_team": "Downstream Publication Ops",
    },
    "TRD-0000": {
        "entity_id": "TRD-0000",
        "entity_type": "trade",
        "client": "Unknown",
        "arrival": {"arrived": True, "source_table": "unknown", "arrived_at": "2026-12-14T12:00:00Z"},
        "workflow": {"status": "UNKNOWN", "stage": "UNKNOWN", "error": None},
        "eligibility": None,
        "sign_offs": None,
        "reference_data": None,
        "publication_log": {"published": False, "last_attempt": None, "downstream_ack": False},
        "owning_team": "Unassigned",
    },
}


@runtime_checkable
class InvestigationDataPort(Protocol):
    def list_cases(self) -> list[dict[str, str]]: ...
    def get_case(self, entity_id: str) -> dict[str, Any] | None: ...


class MockInvestigationAdapter:
    def list_cases(self) -> list[dict[str, str]]:
        return [
            {"entity_id": c["entity_id"], "entity_type": c["entity_type"], "client": c["client"]}
            for c in MOCK_CASES.values()
        ]

    def get_case(self, entity_id: str) -> dict[str, Any] | None:
        normalized = entity_id.strip().upper()
        # Support bare digits like "4471" -> "TRD-4471"
        if normalized.isdigit():
            normalized = f"TRD-{normalized}"
        return MOCK_CASES.get(normalized)


class HttpKBContextAdapter:
    def __init__(self, settings: Settings) -> None:
        self.base_url = settings.knowledge_base_url

    def lookup_term(self, term: str) -> dict[str, Any]:
        try:
            r = httpx.post(f"{self.base_url}/api/v1/context/resolve-term", json={"term": term}, timeout=2.0)
            if r.status_code == 200:
                return {"kb_online": True, "data": r.json()}
        except Exception:
            pass
        return {"kb_online": False, "data": None}

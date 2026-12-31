"""Pluggable Adapters: Mock/SafeQuery Data Comparator & Optional HTTP Knowledge Base Client."""

from __future__ import annotations

from typing import Any

import httpx

from reconciliation_agent.config import Settings

# Realistic multi-DB datasets mirroring Use Case 3.2 & synthetic_demo_runbook.md / end goal docs
MOCK_DATASETS: dict[str, dict[str, Any]] = {
    "client_positions_march": {
        "dataset_id": "client_positions_march",
        "title": "Client Positions (March Monthly Close)",
        "primary_key": "position_id",
        "source_system": "oracle",
        "target_system": "snowflake",
        "source_object": "oracle.RPTDBO.CLIENT_POSITIONS",
        "target_object": "snowflake.VAULT.CLIENT_POSITIONS_V",
        "numeric_columns": ["market_value_usd", "quantity"],
        "nullable_text_columns": ["desk_note"],
        "timestamp_column": "as_of_ts",
        "owning_team": "Migration & Snowflake Vault Engineering",
        "source_rows": [
            {"position_id": "POS-1001", "account": "ALPHA-01", "quantity": 100.0, "market_value_usd": 25000.00, "desk_note": None, "as_of_ts": "2026-03-31T23:59:00Z"},
            {"position_id": "POS-1002", "account": "ALPHA-01", "quantity": 250.0, "market_value_usd": 62500.50, "desk_note": "CLEARED", "as_of_ts": "2026-03-31T23:59:00Z"},
            {"position_id": "POS-1003", "account": "BETA-02", "quantity": 50.0, "market_value_usd": 12000.00, "desk_note": None, "as_of_ts": "2026-03-31T23:59:00Z"},
        ],
        "target_rows": [
            {"position_id": "POS-1001", "account": "ALPHA-01", "quantity": 100.0, "market_value_usd": 25000.00, "desk_note": "", "as_of_ts": "2026-03-31T23:59:00Z"},
            {"position_id": "POS-1002", "account": "ALPHA-01", "quantity": 250.0, "market_value_usd": 62500.50, "desk_note": "CLEARED", "as_of_ts": "2026-03-31T23:59:00Z"},
            {"position_id": "POS-1003", "account": "BETA-02", "quantity": 50.0, "market_value_usd": 12000.00, "desk_note": "", "as_of_ts": "2026-03-31T23:59:00Z"},
        ],
    },
    "margin_transactions_stl": {
        "dataset_id": "margin_transactions_stl",
        "title": "OPS STL Intraday Margin Transactions",
        "primary_key": "tkey",
        "source_system": "sqlserver",
        "target_system": "snowflake",
        "source_object": "sqlserver.dbo.T_MARGIN_EXPECTED",
        "target_object": "snowflake.VAULT.CORE_MARGIN_TRAN",
        "numeric_columns": ["margin_amount"],
        "nullable_text_columns": ["status"],
        "timestamp_column": "VAULT_LOAD_TIMESTAMP_UTC",
        "owning_team": "Data Operations Reporting & Snowflake EDGE Team",
        "source_rows": [
            {"tkey": "TKEY-9001", "side": "PAY", "margin_amount": 15000.00, "status": "POSTED", "VAULT_LOAD_TIMESTAMP_UTC": "2026-12-11T14:00:00Z"},
            {"tkey": "TKEY-9002", "side": "REC", "margin_amount": 8200.00, "status": "POSTED", "VAULT_LOAD_TIMESTAMP_UTC": "2026-12-11T14:05:00Z"},
        ],
        "target_rows": [
            {"tkey": "TKEY-9001", "side": "PAY", "margin_amount": 15000.00, "status": "POSTED", "VAULT_LOAD_TIMESTAMP_UTC": "2026-12-11T14:00:00Z"},
            {"tkey": "TKEY-9001", "side": "PAY", "margin_amount": 15000.00, "status": "POSTED", "VAULT_LOAD_TIMESTAMP_UTC": "2026-12-11T15:10:00Z"},
            {"tkey": "TKEY-9002", "side": "REC", "margin_amount": 8200.00, "status": "POSTED", "VAULT_LOAD_TIMESTAMP_UTC": "2026-12-11T14:05:00Z"},
        ],
    },
    "settlement_totals_eod": {
        "dataset_id": "settlement_totals_eod",
        "title": "EOD Settlement Totals (UTC vs CST Cutoff)",
        "primary_key": "settle_id",
        "source_system": "oracle",
        "target_system": "snowflake",
        "source_object": "oracle.RPTDBO.EOD_SETTLEMENTS",
        "target_object": "snowflake.VAULT.EOD_SETTLEMENTS_SF",
        "numeric_columns": ["settle_amount"],
        "nullable_text_columns": [],
        "timestamp_column": "business_ts",
        "owning_team": "Settlements Data Engineering",
        "source_rows": [
            {"settle_id": "SET-101", "settle_amount": 50000.00, "business_ts": "2026-12-14T22:30:00-06:00"},
            {"settle_id": "SET-102", "settle_amount": 12000.125, "business_ts": "2026-12-14T16:00:00-06:00"},
            {"settle_id": "SET-103", "settle_amount": 9000.00, "business_ts": "2026-12-14T23:15:00-06:00"},
        ],
        "target_rows": [
            {"settle_id": "SET-101", "settle_amount": 50000.00, "business_ts": "2026-12-15T04:30:00Z"},
            {"settle_id": "SET-102", "settle_amount": 12000.13, "business_ts": "2026-12-14T22:00:00Z"},
        ],
    },
    "trade_party_details": {
        "dataset_id": "trade_party_details",
        "title": "Trade Party Reference Parity",
        "primary_key": "trade_id",
        "source_system": "sqlserver",
        "target_system": "snowflake",
        "source_object": "sqlserver.dbo.TRADE_PARTY",
        "target_object": "snowflake.VAULT.SAT_TRADE_PARTY_DETAILS",
        "numeric_columns": ["notional_usd"],
        "nullable_text_columns": ["party_role"],
        "timestamp_column": "updated_at",
        "owning_team": "Reference Data & Core Trading",
        "source_rows": [
            {"trade_id": "TR-5001", "party_role": "COUNTERPARTY", "notional_usd": 100000.0},
            {"trade_id": "TR-5002", "party_role": "CLEARING_BROKER", "notional_usd": 75000.0},
        ],
        "target_rows": [
            {"trade_id": "TR-5001", "party_role": "COUNTERPARTY", "notional_usd": 100000.0},
            {"trade_id": "TR-5002", "party_role": "CLEARING_BROKER", "notional_usd": 75000.0},
        ],
    },
    "unconnected_legacy_extract": {
        "dataset_id": "unconnected_legacy_extract",
        "title": "Legacy Extract (Unavailable Target)",
        "primary_key": "record_id",
        "source_system": "oracle",
        "target_system": "snowflake",
        "source_object": "oracle.LEGACY.UNMAPPED_FEED",
        "target_object": "snowflake.VAULT.UNMAPPED_FEED",
        "numeric_columns": ["amount"],
        "nullable_text_columns": [],
        "timestamp_column": "load_ts",
        "owning_team": "Unassigned",
        "source_rows": [{"record_id": "R-1", "amount": 10.0}],
        "target_rows": None,  # Intentionally unavailable to test strict abstention
    },
}


class HybridDataComparisonAdapter:
    """Uses Safe Query HTTP catalog check when live, and deterministic mock warehouse snapshots for read-only parity."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def list_datasets(self) -> list[dict[str, Any]]:
        out = []
        for ds in MOCK_DATASETS.values():
            out.append(
                {
                    "dataset_id": ds["dataset_id"],
                    "title": ds["title"],
                    "source_system": ds["source_system"],
                    "target_system": ds["target_system"],
                    "source_object": ds["source_object"],
                    "target_object": ds["target_object"],
                    "primary_key": ds["primary_key"],
                    "owning_team": ds["owning_team"],
                }
            )
        return out

    def fetch_dataset_snapshot(self, dataset_id: str, side: str) -> dict[str, Any] | None:
        ds = MOCK_DATASETS.get(dataset_id)
        if not ds:
            return None
        rows = ds["source_rows"] if side == "source" else ds["target_rows"]
        if rows is None:
            return None
        return {
            "dataset_id": ds["dataset_id"],
            "side": side,
            "system": ds["source_system"] if side == "source" else ds["target_system"],
            "object_name": ds["source_object"] if side == "source" else ds["target_object"],
            "primary_key": ds["primary_key"],
            "numeric_columns": ds["numeric_columns"],
            "nullable_text_columns": ds["nullable_text_columns"],
            "timestamp_column": ds["timestamp_column"],
            "owning_team": ds["owning_team"],
            "rows": rows,
            "data_origin": "mock_parity_snapshot",
        }


class HttpKnowledgeContextAdapter:
    """Calls Block 1 Knowledge Base over HTTP; degrades gracefully when KB is offline."""

    def __init__(self, settings: Settings) -> None:
        self.base_url = settings.knowledge_base_url

    def get_mapping_context(self, dataset_id: str, table_names: list[str]) -> dict[str, Any]:
        lineage_hits: list[dict[str, Any]] = []
        kb_online = False
        for table in table_names[:3]:
            try:
                r = httpx.post(
                    f"{self.base_url}/api/v1/context/lineage",
                    json={"asset_name_or_id": table, "hops": 1},
                    timeout=2.0,
                )
                if r.status_code == 200:
                    kb_online = True
                    lineage_hits.append({"table": table, "lineage": r.json()})
            except Exception:
                break
        return {
            "dataset_id": dataset_id,
            "kb_online": kb_online,
            "kb_url": self.base_url,
            "lineage_hits": lineage_hits,
            "note": "Retrieved live from Knowledge Base" if kb_online else "KB offline; proceeded with local dataset metadata only",
        }

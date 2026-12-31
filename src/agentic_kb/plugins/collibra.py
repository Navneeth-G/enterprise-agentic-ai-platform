"""Pluggable Enterprise Data Catalog & Lineage Connector (Collibra Plugin).

In `mock` mode (local FOSS development), returns realistic technical schemas and intra-DB
table/view/stored-procedure lineage across SQL Server, Oracle, and Snowflake—intentionally
reflecting what an enterprise catalog like Collibra knows (technical DDL, columns, intra-DB views/procs)
while leaving cross-system Python glue and tribal abbreviations for `raw_files/` and Developer HITL!

In `rest` mode (Azure Container Apps inside corporate VPN), queries Collibra REST API v2.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

import httpx


@dataclass
class CatalogAsset:
    entity_id: str
    canonical_name: str
    entity_type: str  # table | view | stored_procedure
    database_platform: str  # sqlserver | oracle | snowflake
    schema_name: str
    technical_description: str
    columns: list[dict[str, str]] = field(default_factory=list)
    collibra_asset_urn: str = ""
    certified_in_catalog: bool = True
    source_group: str = ""
    one_row_is: str = ""
    approx_rows: int | None = None
    join_keys: list[str] = field(default_factory=list)


@dataclass
class CatalogLineageEdge:
    source_entity_id: str
    target_entity_id: str
    relation_type: str
    transformation_note: str = ""


class LineageConnector(ABC):
    @abstractmethod
    def fetch_catalog_assets(self) -> list[CatalogAsset]:
        """Return technical database objects registered in the enterprise catalog."""

    @abstractmethod
    def fetch_technical_lineage(self) -> list[CatalogLineageEdge]:
        """Return technical database-level lineage edges."""


class MockCollibraPlugin(LineageConnector):
    """Realistic multi-database Collibra metadata & lineage provider (SQL Server, Oracle, Snowflake)."""

    def fetch_catalog_assets(self) -> list[CatalogAsset]:
        return [
            # ---------------- SQL SERVER (Control & Schedule Configuration DB) ----------------
            CatalogAsset(
                entity_id="table:sqlserver.dbo.T_REPORT_SCHEDULE_CFG",
                canonical_name="T_REPORT_SCHEDULE_CFG",
                entity_type="table",
                database_platform="sqlserver",
                schema_name="dbo",
                technical_description="Master reporting schedule and criteria configuration table in SQL Server control database.",
                columns=[
                    {"name": "REPORT_ID", "type": "INT", "desc": "Report family identifier"},
                    {"name": "CriteriaID", "type": "INT", "desc": "Unique run schedule criteria key (e.g., 16 for ClientBeta, 5 for block-time)"},
                    {"name": "RptKeyID", "type": "VARCHAR(50)", "desc": "Cross-database watermark lookup key referencing Oracle RPT_WATERMARK_LOG"},
                    {"name": "ScheduleCronOrWindow", "type": "VARCHAR(100)", "desc": "Scheduled execution time and suppression window"},
                    {"name": "DeliveryChannels", "type": "VARCHAR(100)", "desc": "Configured Email, MFT share, or Mainframe FTP flags"},
                ],
                collibra_asset_urn="urn:collibra:sqlserver:ctrl:dbo.T_REPORT_SCHEDULE_CFG",
            ),
            CatalogAsset(
                entity_id="table:sqlserver.dbo.T_REPORT_RUN_QUEUE",
                canonical_name="T_REPORT_RUN_QUEUE",
                entity_type="table",
                database_platform="sqlserver",
                schema_name="dbo",
                technical_description="Runtime execution queue and status staging table in SQL Server (`Loaded`, `Processing`, `Delivered`, `LastReportRunTime`).",
                columns=[
                    {"name": "CriteriaID", "type": "INT", "desc": "Foreign key to T_REPORT_SCHEDULE_CFG"},
                    {"name": "RunStatus", "type": "VARCHAR(30)", "desc": "Execution lifecycle state (Loaded, Delivered, Failed)"},
                    {"name": "LastReportRunTime", "type": "DATETIME2", "desc": "Timestamp updated upon delivery completion"},
                ],
                collibra_asset_urn="urn:collibra:sqlserver:ctrl:dbo.T_REPORT_RUN_QUEUE",
            ),
            CatalogAsset(
                entity_id="table:sqlserver.dbo.T_REPORT_SQL_TEMPLATE",
                canonical_name="T_REPORT_SQL_TEMPLATE",
                entity_type="table",
                database_platform="sqlserver",
                schema_name="dbo",
                technical_description="Stores parameterized Snowflake SQL templates (`CustomQuery` with `?1` start and `?2` end placeholders) per CriteriaID.",
                columns=[
                    {"name": "CriteriaID", "type": "INT", "desc": "Criteria identifier linked to T_REPORT_SCHEDULE_CFG"},
                    {"name": "CustomQuery", "type": "NVARCHAR(MAX)", "desc": "Parameterized Snowflake SQL text executed dynamically by Python runner"},
                    {"name": "OutputFileNamePattern", "type": "VARCHAR(255)", "desc": "CSV output filename prefix"},
                ],
                collibra_asset_urn="urn:collibra:sqlserver:ctrl:dbo.T_REPORT_SQL_TEMPLATE",
            ),
            CatalogAsset(
                entity_id="stored_procedure:sqlserver.dbo.usp_EnqueueDueIntradayReports",
                canonical_name="usp_EnqueueDueIntradayReports",
                entity_type="stored_procedure",
                database_platform="sqlserver",
                schema_name="dbo",
                technical_description="SQL Server stored procedure evaluating T_REPORT_SCHEDULE_CFG schedules and upserting due CriteriaID rows into T_REPORT_RUN_QUEUE.",
                columns=[],
                collibra_asset_urn="urn:collibra:sqlserver:ctrl:dbo.usp_EnqueueDueIntradayReports",
            ),
            # ---------------- ORACLE (Watermark & Audit State DB) ----------------
            CatalogAsset(
                entity_id="table:oracle.RPTDBO.RPT_WATERMARK_LOG",
                canonical_name="RPTDBO.RPT_WATERMARK_LOG",
                entity_type="table",
                database_platform="oracle",
                schema_name="RPTDBO",
                technical_description="Oracle report watermark state ledger storing REPORTSTARTTIME and REPORTENDTIME per RptKeyID for incremental extraction windows.",
                columns=[
                    {"name": "RPTKEYID", "type": "VARCHAR2(50)", "desc": "Report watermark key"},
                    {"name": "REPORTSTARTTIME", "type": "TIMESTAMP", "desc": "Lower-bound extraction watermark"},
                    {"name": "REPORTENDTIME", "type": "TIMESTAMP", "desc": "Upper-bound extraction watermark rotated after delivery"},
                    {"name": "UPDATED_BY", "type": "VARCHAR2(60)", "desc": "Service account rotating the watermark"},
                ],
                collibra_asset_urn="urn:collibra:oracle:platform:RPTDBO.RPT_WATERMARK_LOG",
            ),
            CatalogAsset(
                entity_id="view:oracle.RPTDBO.VW_ACTIVE_RPT_WATERMARKS",
                canonical_name="RPTDBO.VW_ACTIVE_RPT_WATERMARKS",
                entity_type="view",
                database_platform="oracle",
                schema_name="RPTDBO",
                technical_description="Oracle view exposing latest active extraction windows from RPTDBO.RPT_WATERMARK_LOG for operational monitoring.",
                columns=[
                    {"name": "RPTKEYID", "type": "VARCHAR2(50)", "desc": "Report watermark key"},
                    {"name": "CURRENT_WINDOW_START", "type": "TIMESTAMP", "desc": "Current window start"},
                    {"name": "CURRENT_WINDOW_END", "type": "TIMESTAMP", "desc": "Current window end"},
                ],
                collibra_asset_urn="urn:collibra:oracle:platform:RPTDBO.VW_ACTIVE_RPT_WATERMARKS",
            ),
            CatalogAsset(
                entity_id="stored_procedure:oracle.RPTDBO.PKG_RPT_WATERMARK_ROTATE_WINDOW",
                canonical_name="RPTDBO.PKG_RPT_WATERMARK.ROTATE_WINDOW",
                entity_type="stored_procedure",
                database_platform="oracle",
                schema_name="RPTDBO",
                technical_description="Oracle PL/SQL package procedure advancing REPORTSTARTTIME and REPORTENDTIME in RPTDBO.RPT_WATERMARK_LOG after confirmed file transfer.",
                columns=[],
                collibra_asset_urn="urn:collibra:oracle:platform:RPTDBO.PKG_RPT_WATERMARK.ROTATE_WINDOW",
            ),
            # ---------------- SNOWFLAKE (CoreVault / EDGE Enterprise Data Vault) ----------------
            CatalogAsset(
                entity_id="table:snowflake.VAULT.CORE_MARGIN_TRAN",
                canonical_name="VAULT.CORE_MARGIN_TRAN",
                entity_type="table",
                database_platform="snowflake",
                schema_name="VAULT",
                technical_description="Snowflake CoreVault Data Vault table holding cleared and bilateral margin trade transactions (`TRAN`), technical `VAULT_LOAD_TIMESTAMP_UTC`, and business `VALID_FROM`.",
                columns=[
                    {"name": "TKEY", "type": "VARCHAR", "desc": "Primary business transaction key"},
                    {"name": "SIDE_ID", "type": "VARCHAR", "desc": "Transaction side identity (client vs counterparty)"},
                    {"name": "VERSION", "type": "NUMBER", "desc": "Business amendment/version sequence"},
                    {"name": "VALID_FROM", "type": "TIMESTAMP_NTZ", "desc": "Business effective timestamp of the trade/margin event"},
                    {"name": "VAULT_LOAD_TIMESTAMP_UTC", "type": "TIMESTAMP_UTC", "desc": "Technical Snowflake ingestion timestamp (can update during upstream replay without business change!)"},
                    {"name": "COUNTERPARTY_GROUP", "type": "VARCHAR", "desc": "Prime broker / counterparty code (e.g., CLIENT_ALPHA, ClientBeta, GS)"},
                    {"name": "MARGIN_AMOUNT", "type": "NUMBER(18,4)", "desc": "Signed margin transaction amount"},
                ],
                collibra_asset_urn="urn:collibra:snowflake:core_dv:VAULT.CORE_MARGIN_TRAN",
            ),
            CatalogAsset(
                entity_id="table:snowflake.VAULT.SAT_TRADE_PARTY_DETAILS",
                canonical_name="VAULT.SAT_TRADE_PARTY_DETAILS",
                entity_type="table",
                database_platform="snowflake",
                schema_name="VAULT",
                technical_description="Snowflake Data Vault satellite table storing fund account, broker routing, and collateral settlement attributes for margin trades.",
                columns=[
                    {"name": "TKEY", "type": "VARCHAR", "desc": "Join key to VAULT.CORE_MARGIN_TRAN"},
                    {"name": "FUND_CODE", "type": "VARCHAR", "desc": "Portfolio / fund code"},
                    {"name": "BROKER_BIC", "type": "VARCHAR", "desc": "Executing/clearing broker identifier"},
                    {"name": "SETTLEMENT_CCY", "type": "VARCHAR", "desc": "Margin currency ISO code"},
                ],
                collibra_asset_urn="urn:collibra:snowflake:core_dv:VAULT.SAT_TRADE_PARTY_DETAILS",
            ),
            CatalogAsset(
                entity_id="view:snowflake.VAULT.VW_STL_INTRADAY_MARGIN",
                canonical_name="VAULT.VW_STL_INTRADAY_MARGIN",
                entity_type="view",
                database_platform="snowflake",
                schema_name="VAULT",
                technical_description="Curated Snowflake view joining VAULT.CORE_MARGIN_TRAN with VAULT.SAT_TRADE_PARTY_DETAILS for FO intraday margin reporting extracts.",
                columns=[
                    {"name": "TKEY", "type": "VARCHAR", "desc": "Business transaction key"},
                    {"name": "VERSION", "type": "NUMBER", "desc": "Transaction version"},
                    {"name": "VALID_FROM", "type": "TIMESTAMP_NTZ", "desc": "Business valid-from timestamp"},
                    {"name": "VAULT_LOAD_TIMESTAMP_UTC", "type": "TIMESTAMP_UTC", "desc": "Technical extraction watermark column"},
                    {"name": "COUNTERPARTY_GROUP", "type": "VARCHAR", "desc": "Broker group (CLIENT_ALPHA, ClientBeta, GS)"},
                    {"name": "MARGIN_AMOUNT", "type": "NUMBER(18,4)", "desc": "Margin call/movement value"},
                    {"name": "FUND_CODE", "type": "VARCHAR", "desc": "Fund identifier"},
                ],
                collibra_asset_urn="urn:collibra:snowflake:core_dv:VAULT.VW_STL_INTRADAY_MARGIN",
            ),
            # ---------------- SAFE QUERY SOURCE: sqlserver_trades (TradesDB) ----------------
            CatalogAsset(
                entity_id="table:sqlserver.dbo.TRADES",
                canonical_name="dbo.TRADES",
                entity_type="table",
                database_platform="sqlserver",
                schema_name="dbo",
                source_group="sqlserver_trades",
                one_row_is="One trade.",
                approx_rows=20000,
                technical_description="Every trade the company made across trading desks.",
                columns=[
                    {"name": "trade_id", "type": "INT", "desc": "Unique number of the trade", "sureness": "final"},
                    {"name": "client_id", "type": "INT", "desc": "The client who traded; joins to CLIENTS.client_id", "sureness": "final"},
                    {"name": "desk_code", "type": "VARCHAR(10)", "desc": "The trading desk that made the trade; joins to DESKS.desk_code", "sureness": "approved by developers"},
                    {"name": "trade_date", "type": "DATE", "desc": "The day the trade was made", "sureness": "final"},
                    {"name": "instrument", "type": "VARCHAR(30)", "desc": "What was traded: AAPL, ASML (shares), EURUSD (currency pair), NL10Y (bond), BRENT (oil)", "sureness": "AI guess"},
                    {"name": "quantity", "type": "DECIMAL(18,4)", "desc": "How many units were traded", "sureness": "approved by developers"},
                    {"name": "price", "type": "DECIMAL(18,4)", "desc": "Price per unit. The trade's value is quantity * price.", "sureness": "approved by developers"},
                    {"name": "status", "type": "VARCHAR(20)", "desc": "DONE for a trade that went through, CANCELLED for one that was cancelled", "sureness": "seen in code"},
                    {"name": "notes", "type": "NVARCHAR(500)", "desc": "Free text written by the desk", "sureness": "AI guess", "label": "not_sure"},
                ],
                join_keys=[
                    "dbo.TRADES.client_id = dbo.CLIENTS.client_id",
                    "dbo.TRADES.desk_code = dbo.DESKS.desk_code",
                ],
                collibra_asset_urn="urn:collibra:sqlserver:tradesdb:dbo.TRADES",
            ),
            CatalogAsset(
                entity_id="table:sqlserver.dbo.CLIENTS",
                canonical_name="dbo.CLIENTS",
                entity_type="table",
                database_platform="sqlserver",
                schema_name="dbo",
                source_group="sqlserver_trades",
                one_row_is="One client.",
                approx_rows=60,
                technical_description="The company's clients with PII privacy labels enforced.",
                columns=[
                    {"name": "client_id", "type": "INT", "desc": "Unique number of the client", "sureness": "final"},
                    {"name": "client_name", "type": "NVARCHAR(200)", "desc": "The client's full name", "sureness": "final", "label": "private"},
                    {"name": "email", "type": "NVARCHAR(200)", "desc": "The client's email address", "sureness": "final", "label": "private"},
                    {"name": "phone", "type": "NVARCHAR(50)", "desc": "The client's phone number", "sureness": "final", "label": "private"},
                    {"name": "country_code", "type": "CHAR(2)", "desc": "Two-letter country code where the client is based", "sureness": "approved by developers"},
                    {"name": "segment", "type": "VARCHAR(30)", "desc": "Kind of client: RETAIL, CORPORATE or INSTITUTIONAL", "sureness": "AI guess"},
                ],
                collibra_asset_urn="urn:collibra:sqlserver:tradesdb:dbo.CLIENTS",
            ),
            CatalogAsset(
                entity_id="table:sqlserver.dbo.DESKS",
                canonical_name="dbo.DESKS",
                entity_type="table",
                database_platform="sqlserver",
                schema_name="dbo",
                source_group="sqlserver_trades",
                one_row_is="One desk.",
                approx_rows=4,
                technical_description="The trading desks (EQ, FX, FI, CM).",
                columns=[
                    {"name": "desk_code", "type": "VARCHAR(10)", "desc": "Two-letter code of the desk: EQ (Equities), FX (Foreign exchange), FI (Fixed income), CM (Commodities)", "sureness": "final"},
                    {"name": "desk_name", "type": "NVARCHAR(100)", "desc": "The desk's full name", "sureness": "final"},
                ],
                collibra_asset_urn="urn:collibra:sqlserver:tradesdb:dbo.DESKS",
            ),
            CatalogAsset(
                entity_id="table:sqlserver.dbo.DESK_TARGETS",
                canonical_name="dbo.DESK_TARGETS",
                entity_type="table",
                database_platform="sqlserver",
                schema_name="dbo",
                source_group="sqlserver_trades",
                one_row_is="One desk's target for one year.",
                approx_rows=8,
                technical_description="The number of trades each desk aims for in a year.",
                columns=[
                    {"name": "desk_code", "type": "VARCHAR(10)", "desc": "The trading desk; joins to DESKS.desk_code", "sureness": "final"},
                    {"name": "target_year", "type": "INT", "desc": "The year the target is for, for example 2026", "sureness": "final"},
                    {"name": "target_trades", "type": "INT", "desc": "How many trades the desk aims to make that year", "sureness": "approved by developers"},
                    {"name": "note", "type": "NVARCHAR(500)", "desc": "Free text about the target", "sureness": "AI guess", "label": "not_sure"},
                ],
                join_keys=["dbo.DESK_TARGETS.desk_code = dbo.DESKS.desk_code"],
                collibra_asset_urn="urn:collibra:sqlserver:tradesdb:dbo.DESK_TARGETS",
            ),
            # ---------------- SAFE QUERY SOURCE: oracle_trades (FREEPDB1) ----------------
            CatalogAsset(
                entity_id="table:oracle.TRADES.TRADES",
                canonical_name="TRADES.TRADES",
                entity_type="table",
                database_platform="oracle",
                schema_name="TRADES",
                source_group="oracle_trades",
                one_row_is="One trade.",
                approx_rows=20000,
                technical_description="Every trade the company made (Oracle trade store).",
                columns=[
                    {"name": "TRADE_ID", "type": "NUMBER", "desc": "Unique number of the trade", "sureness": "final"},
                    {"name": "CLIENT_ID", "type": "NUMBER", "desc": "The client who traded; joins to CLIENTS.client_id", "sureness": "final"},
                    {"name": "DESK_CODE", "type": "VARCHAR2(10)", "desc": "The trading desk that made the trade; joins to DESKS.desk_code", "sureness": "approved by developers"},
                    {"name": "TRADE_DATE", "type": "DATE", "desc": "The day the trade was made", "sureness": "final"},
                    {"name": "INSTRUMENT", "type": "VARCHAR2(30)", "desc": "What was traded: AAPL, ASML (shares), EURUSD (currency pair), NL10Y (bond), BRENT (oil)", "sureness": "AI guess"},
                    {"name": "QUANTITY", "type": "NUMBER(18,4)", "desc": "How many units were traded", "sureness": "approved by developers"},
                    {"name": "PRICE", "type": "NUMBER(18,4)", "desc": "Price per unit. The trade's value is quantity * price.", "sureness": "approved by developers"},
                    {"name": "STATUS", "type": "VARCHAR2(20)", "desc": "DONE for a trade that went through, CANCELLED for one that was cancelled", "sureness": "seen in code"},
                    {"name": "NOTES", "type": "VARCHAR2(500)", "desc": "Free text written by the desk", "sureness": "AI guess", "label": "not_sure"},
                ],
                join_keys=[
                    "TRADES.TRADES.CLIENT_ID = TRADES.CLIENTS.CLIENT_ID",
                    "TRADES.TRADES.DESK_CODE = TRADES.DESKS.DESK_CODE",
                ],
                collibra_asset_urn="urn:collibra:oracle:freepdb1:TRADES.TRADES",
            ),
            CatalogAsset(
                entity_id="table:oracle.TRADES.CLIENTS",
                canonical_name="TRADES.CLIENTS",
                entity_type="table",
                database_platform="oracle",
                schema_name="TRADES",
                source_group="oracle_trades",
                one_row_is="One client.",
                approx_rows=60,
                technical_description="The company's clients in Oracle with PII privacy labels enforced.",
                columns=[
                    {"name": "CLIENT_ID", "type": "NUMBER", "desc": "Unique number of the client", "sureness": "final"},
                    {"name": "CLIENT_NAME", "type": "VARCHAR2(200)", "desc": "The client's full name", "sureness": "final", "label": "private"},
                    {"name": "EMAIL", "type": "VARCHAR2(200)", "desc": "The client's email address", "sureness": "final", "label": "private"},
                    {"name": "PHONE", "type": "VARCHAR2(50)", "desc": "The client's phone number", "sureness": "final", "label": "private"},
                    {"name": "COUNTRY_CODE", "type": "CHAR(2)", "desc": "Two-letter country code where the client is based", "sureness": "approved by developers"},
                    {"name": "SEGMENT", "type": "VARCHAR2(30)", "desc": "Kind of client: RETAIL, CORPORATE or INSTITUTIONAL", "sureness": "AI guess"},
                ],
                collibra_asset_urn="urn:collibra:oracle:freepdb1:TRADES.CLIENTS",
            ),
            CatalogAsset(
                entity_id="table:oracle.TRADES.DESKS",
                canonical_name="TRADES.DESKS",
                entity_type="table",
                database_platform="oracle",
                schema_name="TRADES",
                source_group="oracle_trades",
                one_row_is="One desk.",
                approx_rows=4,
                technical_description="The trading desks in Oracle.",
                columns=[
                    {"name": "DESK_CODE", "type": "VARCHAR2(10)", "desc": "Two-letter code of the desk: EQ (Equities), FX (Foreign exchange), FI (Fixed income), CM (Commodities)", "sureness": "final"},
                    {"name": "DESK_NAME", "type": "VARCHAR2(100)", "desc": "The desk's full name", "sureness": "final"},
                ],
                collibra_asset_urn="urn:collibra:oracle:freepdb1:TRADES.DESKS",
            ),
        ]

    def fetch_technical_lineage(self) -> list[CatalogLineageEdge]:
        return [
            # SQL Server intra-DB lineage
            CatalogLineageEdge(
                source_entity_id="stored_procedure:sqlserver.dbo.usp_EnqueueDueIntradayReports",
                target_entity_id="table:sqlserver.dbo.T_REPORT_SCHEDULE_CFG",
                relation_type="READS_FROM",
                transformation_note="Evaluates due CriteriaID schedules",
            ),
            CatalogLineageEdge(
                source_entity_id="stored_procedure:sqlserver.dbo.usp_EnqueueDueIntradayReports",
                target_entity_id="table:sqlserver.dbo.T_REPORT_RUN_QUEUE",
                relation_type="WRITES_TO",
                transformation_note="Upserts due CriteriaID rows with status='Loaded'",
            ),
            CatalogLineageEdge(
                source_entity_id="table:sqlserver.dbo.T_REPORT_SQL_TEMPLATE",
                target_entity_id="table:sqlserver.dbo.T_REPORT_SCHEDULE_CFG",
                relation_type="DEPENDS_ON",
                transformation_note="Joined on CriteriaID",
            ),
            # Oracle intra-DB lineage
            CatalogLineageEdge(
                source_entity_id="view:oracle.RPTDBO.VW_ACTIVE_RPT_WATERMARKS",
                target_entity_id="table:oracle.RPTDBO.RPT_WATERMARK_LOG",
                relation_type="READS_FROM",
                transformation_note="Projects active REPORTSTARTTIME and REPORTENDTIME windows",
            ),
            CatalogLineageEdge(
                source_entity_id="stored_procedure:oracle.RPTDBO.PKG_RPT_WATERMARK_ROTATE_WINDOW",
                target_entity_id="table:oracle.RPTDBO.RPT_WATERMARK_LOG",
                relation_type="WRITES_TO",
                transformation_note="Advances REPORTSTARTTIME/REPORTENDTIME watermark after delivery",
            ),
            # Snowflake intra-DB lineage
            CatalogLineageEdge(
                source_entity_id="view:snowflake.VAULT.VW_STL_INTRADAY_MARGIN",
                target_entity_id="table:snowflake.VAULT.CORE_MARGIN_TRAN",
                relation_type="READS_FROM",
                transformation_note="Selects active margin trade rows and watermark timestamps",
            ),
            CatalogLineageEdge(
                source_entity_id="view:snowflake.VAULT.VW_STL_INTRADAY_MARGIN",
                target_entity_id="table:snowflake.VAULT.SAT_TRADE_PARTY_DETAILS",
                relation_type="READS_FROM",
                transformation_note="Enriches margin trades with fund and broker settlement details on TKEY",
            ),
        ]


class CollibraRESTPlugin(LineageConnector):
    """Production Collibra Data Intelligence Cloud REST v2 Adapter (Bearer Token or Basic Auth)."""

    def __init__(self, base_url: str, api_token: str, username: str = "", password: str = ""):
        self.base_url = base_url.rstrip("/")
        self.api_token = api_token
        self.username = username
        self.password = password

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self.api_token:
            headers["Authorization"] = f"Bearer {self.api_token}"
        return headers

    def _auth(self) -> tuple[str, str] | None:
        if not self.api_token and self.username:
            return (self.username, self.password)
        return None

    def fetch_catalog_assets(self) -> list[CatalogAsset]:
        """Pull registered Tables, Views, and Stored Procedures from Collibra REST v2 `/assets`."""
        if not self.base_url:
            return []
        with httpx.Client(timeout=15.0) as client:
            resp = client.get(
                f"{self.base_url}/assets",
                headers=self._headers(),
                auth=self._auth(),
                params={"limit": 500},
            )
            resp.raise_for_status()
            items: list[dict[str, Any]] = resp.json().get("results", [])

        assets: list[CatalogAsset] = []
        for item in items:
            raw_type = item.get("type", {}).get("name", "Table").lower()
            etype = (
                "view"
                if "view" in raw_type
                else ("stored_procedure" if "proc" in raw_type else "table")
            )
            domain_name = item.get("domain", {}).get("name", "snowflake").lower()
            plat = (
                "sqlserver"
                if ("sql server" in domain_name or "mssql" in domain_name)
                else ("oracle" if "oracle" in domain_name else "snowflake")
            )
            name = item.get("displayName") or item.get("name") or "unknown"
            assets.append(
                CatalogAsset(
                    entity_id=f"{etype}:{plat}.{name}",
                    canonical_name=name,
                    entity_type=etype,
                    database_platform=plat,
                    schema_name=item.get("domain", {}).get("name", "default"),
                    technical_description=item.get("status", {}).get("name", "Certified in Collibra"),
                    collibra_asset_urn=f"urn:collibra:{item.get('id')}",
                )
            )
        return assets

    def fetch_technical_lineage(self) -> list[CatalogLineageEdge]:
        """Pull upstream/downstream asset relations from Collibra REST v2 `/relations`."""
        if not self.base_url:
            return []
        with httpx.Client(timeout=15.0) as client:
            resp = client.get(
                f"{self.base_url}/relations",
                headers=self._headers(),
                auth=self._auth(),
                params={"limit": 1000},
            )
            resp.raise_for_status()
            relations: list[dict[str, Any]] = resp.json().get("results", [])

        edges: list[CatalogLineageEdge] = []
        for rel in relations:
            src_name = rel.get("source", {}).get("name")
            tgt_name = rel.get("target", {}).get("name")
            if not src_name or not tgt_name:
                continue
            rel_type_name = (rel.get("type", {}).get("role") or "DEPENDS_ON").upper().replace(" ", "_")
            edges.append(
                CatalogLineageEdge(
                    source_entity_id=f"table:snowflake.{src_name}",
                    target_entity_id=f"table:snowflake.{tgt_name}",
                    relation_type=rel_type_name,
                    transformation_note=f"Collibra relation id={rel.get('id', '')}",
                )
            )
        return edges


def build_collibra_connector(mode: str, base_url: str = "", api_token: str = "") -> LineageConnector:
    if mode == "rest" and base_url:
        return CollibraRESTPlugin(base_url=base_url, api_token=api_token)
    return MockCollibraPlugin()

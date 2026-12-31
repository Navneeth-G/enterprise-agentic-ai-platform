# Synthetic Intraday Settlement Reporting Runbook (Fictitious Demo Data)

> **Disclaimer:** 100% synthetic, fictitious sample document for testing the open-source Agentic Knowledge Base compiler. Contains no real organization, client, schema, or production data.

## 1. Overview
Operations (`OPS`) runs scheduled intraday settlement (`STL`) extracts for fictitious demo accounts (`ClientAlpha` and `ClientBeta`).
Upstream replays can refresh `VAULT_LOAD_TIMESTAMP_UTC` without changing underlying business transactions.
Note: A filter condition `TRAN.VALID_FROM < CURRENT_DATE()` was discussed as a cutoff filter; its exact deployed effectiveness is NOT confirmed and it is not a proven duplicate fix.

## 2. End-to-End Synthetic Data Flow
- Scheduler script `snowflake_intraday_report.py` reads `sqlserver.dbo.T_REPORT_SCHEDULE_CFG` and queues due runs into `sqlserver.dbo.T_REPORT_RUN_QUEUE` via `sqlserver.dbo.usp_EnqueueDueIntradayReports`.
- Parameterized SQL templates (`?1`, `?2`) are loaded from `sqlserver.dbo.T_REPORT_SQL_TEMPLATE`.
- Extraction watermark bounds (`REPORTSTARTTIME`, `REPORTENDTIME`) live in Oracle `RPTDBO.RPT_WATERMARK_LOG` (projected by `RPTDBO.VW_ACTIVE_RPT_WATERMARKS` and rotated by `RPTDBO.PKG_RPT_WATERMARK_ROTATE_WINDOW`).
- Core margin rows are queried from Snowflake `VAULT.CORE_MARGIN_TRAN` and `VAULT.SAT_TRADE_PARTY_DETAILS` (joined in `VAULT.VW_STL_INTRADAY_MARGIN`), written to CSV, and delivered via Email, MFT, or mainframe ARC_BATCH transfer to `DownstreamOMS`.

## 3. Operational Failure Matrix
- **File not generated:** Verify Snowflake `VAULT` load health and SQL Server schedule tables before human-approved rerun.
- **File unreadable:** Check ASCII vs binary transfer settings; do not alter shared FTP settings ad hoc.
- **Duplicate transactions:** Compare `TKEY`, `VERSION`, `VALID_FROM`, and `VAULT_LOAD_TIMESTAMP_UTC`.
- **Watermark rotation failure:** Inspect `RPTDBO.RPT_WATERMARK_LOG`; never perform a blind resend until prior delivery is reconciled.

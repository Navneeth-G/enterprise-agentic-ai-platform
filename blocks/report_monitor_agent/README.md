# Block 5: Missed Client Report & Pipeline Monitor (`Use Case 3.4`)

Proactive alert ingestion (Airflow / Control-M / dbt / Kafka / Snowflake / FTP-ARCHIVE) with **alert-storm deduplication**, `synthetic_demo_runbook.md` failure-matrix diagnostics, **no blind resend** enforcement, and human-approved recovery tickets.

- **Default Host Port:** `8103` (container `8080`)
- **Zero cross-block Python imports.**
- **Run Standalone:** `docker build -t agentic-report-monitor . && docker run -p 8103:8080 agentic-report-monitor`
- **Run Tests:** `pytest -v`

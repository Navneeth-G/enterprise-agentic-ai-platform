# Block 3: Cross-DB Reconciliation Agent (`Use Case 3.2`)

Standalone, plug-and-play agent that compares **Snowflake** vs **Oracle / SQL Server** datasets (read-only), classifies mismatch root causes, drafts suggested SQL fixes for human review, and saves immutable SHA-256 evidence packs.

- **Default Host Port:** `8101` (container `8080`)
- **Cross-Block Coupling:** **Zero Python imports** from any other block. Talks to Knowledge Base (`KNOWLEDGE_BASE_URL`) and Safe Query (`SAFE_QUERY_URL`) over HTTP only, and degrades gracefully if offline.
- **MCP Server:** `python -m reconciliation_agent.mcp_server`
- **REST Endpoints:** `/healthz`, `/api/v1/status`, `/api/v1/mcp/tools`, `/api/v1/datasets`, `/api/v1/reconcile`, `/api/v1/runs`, `/api/v1/approvals`, `/api/v1/kill-switch`, `/api/v1/audit`
- **Run Standalone:** `docker build -t agentic-recon . && docker run -p 8101:8080 agentic-recon`
- **Run Tests:** `pytest -v`

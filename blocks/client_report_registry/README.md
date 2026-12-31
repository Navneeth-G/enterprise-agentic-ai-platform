# Block 6: Client Report Registry & Lifecycle Agent (`Use Case 3.5`)

Single unified registry of all client reports with **human-approved lifecycle change requests** (`ONBOARD_NEW`, `MODIFY`, `PAUSE`, `RESUME`, `DISABLE`), dry-run KB impact check, immutable version history, and instant manager rollback.

- **Default Host Port:** `8104` (container `8080`)
- **Zero cross-block Python imports.**
- **Run Standalone:** `docker build -t agentic-report-registry . && docker run -p 8104:8080 agentic-report-registry`
- **Run Tests:** `pytest -v`

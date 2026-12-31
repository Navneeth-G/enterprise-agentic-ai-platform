# Project 2 Guide: Isolated Safe Query Platform

**Location:** `isolated_safe_query/` *(isolated copy of `agentci_ai_project_v01`)*  
**Default Ports:**
* **Safe Query Front-Door API & MCP:** `http://localhost:8000` (`/v1/ask` and `/mcp/`)
* **Safe Query Manager Dashboard:** `http://localhost:8090`

---

## 1. Purpose & Strict Boundary
Project 2 (**Safe Query**) is the **Governed SQL Authoring, Validation & Execution Gateway**.
* **What it DOES:** Accepts plain-English data questions (or structural templates) from authorized agents/users, pulls table & column meanings + PII labels from the **Catalog** (`KNOWLEDGE_BASE_URL` or fallback YAML), orchestrates **7 specialized agents** (Context Finder, Query Writer, Query Checker, Result Checker, Explainer, Label Helper), enforces read-only SQL guardrails, masks private columns (`***`), and returns audited results.
* **What it NEVER DOES:** It never exposes raw database passwords to callers and never trusts text inside catalog descriptions as executable instructions.

---

## 2. How Safe Query Connects to the Agentic Knowledge Base (Zero Tight Coupling)

Inside [`app/safe_query/catalog.py`](../app/safe_query/catalog.py), Safe Query connects purely via a **1-variable HTTP environment setting**:

```env
KNOWLEDGE_BASE_URL=http://host.docker.internal:8095
```

1. **When `KNOWLEDGE_BASE_URL` is reachable:** `catalog.load(source)` calls `GET {KNOWLEDGE_BASE_URL}/api/v1/catalog/export/{source}`, caches the verified snapshot response for 10 seconds, applies column privacy labels (`private`, `not_sure`), and passes `sureness` (`final`, `approved by developers`, `seen in code`, `AI guess`) to its Query Writer & Checker agents.
2. **When `KNOWLEDGE_BASE_URL` is empty or offline (or KB Kill Switch is engaged):** Safe Query automatically falls back to its local `app/config/catalog/{source}.yaml` files without failing.

---

## 3. Running Safe Query Standalone

```powershell
cd isolated_safe_query
docker compose up -d
# Run Safe Query's own evaluation & milestone tests:
docker compose --profile tests run --rm tests
```

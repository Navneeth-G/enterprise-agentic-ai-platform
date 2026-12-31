# Project 1 Guide: Agentic Knowledge Base & Context Platform

**Location:** Root workspace (`src/agentic_kb/`)  
**Default Port:** `http://localhost:8095` *(runs cleanly alongside Airflow on `8080` and Safe Query on `8000` / `8090`)*

---

## 1. Purpose & Strict Boundary
Project 1 is the **Enterprise Knowledge Compiler & Truth Engine**.
* **What it DOES:** Ingests raw `.md` docs + `.sql` definitions + **Collibra** lineage, interviews the **5 Eligible Developers** on missing terms, enforces the **Manager's 100% Canonical Lock**, compiles immutable **Blob Storage Snapshots (`v001`, `v002`...)**, and serves verified table/column/lineage/privacy context over **HTTP REST & MCP** with hot semantic paraphrase caching.
* **What it NEVER DOES:** It **never writes SQL queries** for end-users, **never executes SQL** on production databases, and **never stores database passwords**.

---

## 2. Core Endpoints Exposed to Downstream Teams (Safe Query & Other Agents)

| Interface | Endpoint / Tool | Purpose |
| :--- | :--- | :--- |
| **Universal Catalog REST** | `GET /api/v1/catalog/export/{source}` | Exports verified tables, column meanings, `sureness` (`final`, `approved by developers`, `seen in code`, `AI guess`), PII privacy labels (`private`), and `joins` for any source (`sqlserver_trades`, `oracle_trades`, `snowflake`, etc.). |
| **Pre-SQL Discovery REST** | `POST /api/v1/context/discover-assets` | Returns top 3–5 relevant tables/views + cross-DB lineage within ~450 tokens (~95% token savings). |
| **Glossary & Lineage REST** | `POST /api/v1/context/resolve-term`<br>`POST /api/v1/context/lineage` | Resolves business abbreviations (`0%` abstention if unknown) and traverses multi-hop cross-DB dependencies. |
| **MCP Server (6 Tools)** | `python -m agentic_kb.interfaces.mcp_server` | Exposes `export_source_catalog`, `discover_relevant_assets`, `get_table_deep_context`, `get_lineage_subgraph`, `resolve_business_term`, and `validate_and_explain_sql`. |
| **Manager & Dev Web UI** | `http://localhost:8095` | 7-stage Live Color DAG, Global Emergency Kill Switch (`ACTIVE` / `FREEZE_BUILD` / `KILL_ALL`), 1-second version rollback, and Developer Chat. |

---

## 3. Running & Verifying Project 1 Standalone

```powershell
# Run full automated test suite (11 tests including Safe Query contract tests) + start on :8095
.\verify_project.ps1
```

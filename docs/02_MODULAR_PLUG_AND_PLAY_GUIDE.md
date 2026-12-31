# Modular & Plug-and-Play Architecture Guide (For Team Leads & Engineers)

Yes — **100% of this codebase was built using Hexagonal Architecture ("Ports & Adapters") and Dependency Injection**. No component reaches directly into hardcoded external infrastructure.

---

## 1. Visual Plug-and-Play Architecture Map

Every box on the **outer ring** is a **swappable plugin adapter** implementing a formal Python `Protocol` defined in [`src/agentic_kb/ports.py`](../src/agentic_kb/ports.py) and wired in [`src/agentic_kb/container.py`](../src/agentic_kb/container.py). The **inner core** never changes when you swap outer plugins.

```mermaid
flowchart TD
    subgraph OuterAdapters["Swappable Outer Adapters (Plug-and-Play via ports.py)"]
        P_LLM["LLM Adapter: Ollama Local <-> Azure OpenAI / Copilot API"]
        P_CAT["Catalog Adapter: MockCollibra <-> Collibra REST / Purview / DataHub"]
        P_SQL["SQL AST Adapter: sqlglot (SQL Server, Oracle, Snowflake + 20 Dialects)"]
        P_BLOB["Snapshot Adapter: Local Disk <-> Azure Blob Storage / S3"]
        P_NOTIF["Alert Adapter: In-App Inbox <-> Corporate SMTP / MS Teams / Slack"]
        P_UI["Serving Adapters: MCP stdio + FastAPI REST + Web UI + Airflow DAG"]
    end

    subgraph CoreBrain["Immutable Core AI Engineering Domain (Zero Changes Needed on Swap)"]
        CORE["• Bounded Agentic Loop Engine (loop_engine.py)
        • Token-Budgeted Context Engineer (context_engineer.py)
        • 7-Stage DAG State Machine (compiler_dag.py)
        • 5-Dev Conflict & Manager Lock Arbiter (arbiter.py)
        • Prompt Injection & RBAC Guardrails (security/)"]
    end

    P_LLM <--> CORE
    P_CAT <--> CORE
    P_SQL <--> CORE
    CORE <--> P_BLOB
    CORE <--> P_NOTIF
    CORE <--> P_UI
```

---

## 2. Module-by-Module Responsibility Table

| Module File | Single Responsibility | Depends On | Can Be Extended / Swapped Independently? |
| :--- | :--- | :--- | :--- |
| `src/agentic_kb/ports.py` | Formal `@runtime_checkable Protocol` interfaces for all plugins | Standard library only | Defines the contracts for new plugins |
| `src/agentic_kb/config.py` | 12-Factor environment variable settings | `os`, `pathlib` | Yes — add env flags without touching logic |
| `src/agentic_kb/security/guardrails.py` | Prompt injection firewall, XML sandboxing, secret redaction, static SQL check | `re`, `secrets` | Yes — add new regex/classifier rules in 1 list |
| `src/agentic_kb/security/rbac.py` | Role hierarchy (`DOWNSTREAM_AGENT`, `VIEWER`, `ELIGIBLE_DEV`, `MANAGER`) | Standard library | Yes — map directly to Entra ID / JWT claims |
| `src/agentic_kb/storage/state_db.py` | Operational state (Kill Switch, DAG colors, Claims Ledger, Sessions, Audit) | `sqlite3` (Postgres-ready DDL) | Yes — swap connection driver to `psycopg` |
| `src/agentic_kb/storage/blob_store.py` | Compiles & queries immutable snapshots (`v001..vN`) + 1s rollback | `sqlite3` FTS5, `pyyaml` | Implements `SnapshotStoragePort` |
| `src/agentic_kb/plugins/collibra.py` | Fetches technical DB schemas & intra-DB lineage | `httpx` | Implements `LineageCatalogPort` |
| `src/agentic_kb/plugins/sql_lineage.py` | Zero-execution multi-dialect SQL AST lineage extraction | `sqlglot` | Supports 20+ SQL dialects out of the box |
| `src/agentic_kb/plugins/notifications.py` | Routes "Need Help" & Conflict alerts | `smtplib`, `StateDB` | Implements `NotificationChannelPort` |
| `src/agentic_kb/llm/provider.py` | Calls local Ollama or Enterprise OpenAI-compatible LLMs | `httpx` | Implements `LLMProviderPort` |
| `src/agentic_kb/agents/loop_engine.py` | Bounded `PLAN -> ACT -> OBSERVE -> CRITIQUE` execution loop | Pure Python | Reusable for any new agent workflow |
| `src/agentic_kb/agents/context_engineer.py` | Token-budgeted subgraph & card assembly + savings telemetry | Pure Python | Tune ranking weights or budgets independently |
| `src/agentic_kb/agents/arbiter.py` | Peer conflict detection & Manager 100% Canonical Hard Lock | `StateDB`, `NotificationChannelPort` | Pure domain governance rules |
| `src/agentic_kb/agents/compiler_dag.py` | Orchestrates the 7-stage compilation pipeline | Injected Ports via `container.py` | Add Stage 8 or new file parsers modularly |
| `src/agentic_kb/interfaces/mcp_server.py` | Exposes MCP tools to Claude / Copilot / LangGraph agents | `mcp` SDK | Add a 6th `@mcp.tool()` in ~10 lines |
| `src/agentic_kb/interfaces/api.py` | FastAPI HTTP gateway & RBAC header resolver | `fastapi`, `pydantic` | Clean REST router layer |

---

## 3. "How Do We Add X Later?" — Plug-and-Play Recipes for Your Team Lead

### Recipe 1: Switch From Local Ollama to Company Copilot / Azure OpenAI API
* **Code Changes Required:** **0 lines.**
* **How:** Set three environment variables in Azure Container Apps:
  ```env
  LLM_PROVIDER=openai_compatible
  LLM_BASE_URL=https://<company-llm-gateway>/v1
  LLM_MODEL=gpt-4o
  LLM_API_KEY=<injected-by-devops-keyvault>
  ```

### Recipe 2: Connect Live Corporate Collibra (or Add Microsoft Purview / DataHub)
* **For Collibra:** Set `COLLIBRA_MODE=rest`, `COLLIBRA_BASE_URL`, and `COLLIBRA_API_TOKEN`.
* **For Another Catalog (e.g., Purview or DataHub):** Create `src/agentic_kb/plugins/purview.py` implementing the two methods of `LineageCatalogPort` (`fetch_catalog_assets` and `fetch_technical_lineage`) and select it in `container.py`. Core DAG and agents remain 100% untouched.

### Recipe 3: Add a 4th or 5th Database Dialect (e.g., PostgreSQL, DB2, BigQuery, Databricks)
* **File to Edit:** `src/agentic_kb/plugins/sql_lineage.py` -> add `"db2": "db2"` or `"databricks": "databricks"` to `DIALECT_MAP`. `sqlglot` natively parses 20+ enterprise SQL dialects statically.

### Recipe 4: Add Microsoft Teams or Slack Webhook Alerts Alongside Email
* **File to Add:** Create `TeamsNotificationAdapter` implementing `NotificationChannelPort` (or add `_try_teams_webhook()` inside `notifications.py`).

### Recipe 5: Add a New Tool for Downstream AI Agents
* **File to Edit:** Add one method on `KnowledgeQueryAgent` (`query_agent.py`) and decorate a 10-line wrapper with `@mcp.tool()` in `mcp_server.py`. Every MCP-compatible downstream agent discovers the new tool automatically.

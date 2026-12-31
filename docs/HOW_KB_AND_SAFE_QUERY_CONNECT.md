# How Project 1 (Agentic Knowledge Base) & Project 2 (Safe Query) Connect

**Design Principle:** **100% Loose Coupling & Total Isolation.**  
Both projects run in their own folders, their own Docker containers, and their own databases with **zero shared Python imports**. Any other team in your company building *their own* Safe Query, Snowflake Gateway, or Microsoft Foundry Agent can connect to the Knowledge Base using the exact same open HTTP REST or MCP contract in 5 minutes.

---

## 1. Visual Architecture: Two Isolated Projects, One Open Contract

```mermaid
flowchart LR
    subgraph P1["PROJECT 1: Agentic Knowledge Base (:8095)"]
        RAW["raw_files/ (.md) + Collibra"] --> DAG["7-Stage Compiler DAG"]
        DEVS["5 Devs + Manager 100% Lock"] --> DAG
        DAG --> SNAP["Immutable Blob Snapshots (v001, v002) + Hot RAM Cache"]
        SNAP --> KBAPI["Open REST (/api/v1/catalog/export/*) & MCP Server"]
    end

    subgraph P2["PROJECT 2: Your Isolated Safe Query (:8000 / :8090)"]
        SQCAT["safe_query/catalog.py (KNOWLEDGE_BASE_URL)"]
        SQAGENTS["7 Safe Query Agents (Finder -> Writer -> Checker -> Runner)"]
        SQTPL["5 Structural Templates (list_objects, describe_table, column_profile)"]
        SQCAT --> SQAGENTS
    end

    subgraph P3["ANY OTHER TEAM'S SQL / SUPPORT AGENT"]
        OTHER["Team B Safe Query / Teams DataPlatform Bot / Foundry Agent"]
    end

    KBAPI ==>|"1. Verified Tables, Meanings, PII Labels, Joins & Sureness"| SQCAT
    KBAPI ==>|"Same Open HTTP / MCP Contract"| OTHER
    SQTPL -.->|"2. Optional Read-Only Metadata Discovery (No DB Passwords in KB!)"| DAG
```

---

## 2. Division of Responsibilities (Zero Overlap)

| Responsibility | Project 1: Agentic Knowledge Base (`:8095`) | Project 2: Isolated Safe Query (`:8000` / `:8090`) |
| :--- | :--- | :--- |
| **Reads `.md` Runbooks & Collibra Lineage?** | **YES** (Compiles cross-DB graph & cards) | No |
| **Interviews 5 Devs & Enforces Manager 100% Lock?** | **YES** (`0% -> 80% -> 40% Disputed -> 100% Locked`) | No |
| **Versions Knowledge in Blob Storage (`v001..vN`)?** | **YES** (1-second promote or rollback) | No |
| **Holds Database Credentials & Runs Read-Only SQL?** | **NEVER** (0 DB passwords, 0 SQL execution) | **YES** (Enforces guardrails, row caps & PII masking `***`) |
| **Writes & Validates Live SQL Queries?** | **NEVER** | **YES** (Query Writer + Query Checker + Result Checker) |

---

## 3. Exact Handshake Contract Between the Two Projects

### Direction A — Safe Query Pulls Verified Meaning Before Writing SQL
Before Safe Query writes any SQL for a database source (e.g., `sqlserver_trades`, `oracle_trades`, or `snowflake`), it calls:

`GET http://localhost:8095/api/v1/catalog/export/{source}` *(or MCP tool `export_source_catalog`)*

**What Knowledge Base Returns (from active Production Snapshot + O(1) RAM Cache):**
```json
{
  "source": "sqlserver_trades",
  "snapshot_version": "v002",
  "provider": "agentic_knowledge_base",
  "tables": {
    "dbo.TRADES": {
      "purpose": "Every trade the company made across trading desks.",
      "one_row_is": "One trade.",
      "sureness": "final",
      "columns": {
        "trade_id":   {"type": "INT", "meaning": "Unique number of the trade", "sureness": "final"},
        "instrument": {"type": "VARCHAR(30)", "meaning": "Approved ISIN or ticker symbol", "sureness": "final"}
      }
    },
    "dbo.CLIENTS": {
      "purpose": "The company's clients with PII privacy labels enforced.",
      "columns": {
        "client_name": {"type": "NVARCHAR(200)", "meaning": "Client full name", "sureness": "final", "label": "private"}
      }
    }
  },
  "joins": [
    "dbo.TRADES.client_id = dbo.CLIENTS.client_id",
    "dbo.TRADES.desk_code = dbo.DESKS.desk_code"
  ]
}
```

**Governance State Mapping (Automatic):**
* `MANAGER_LOCKED (100%)` $\rightarrow$ `sureness: "final"`
* `DEV_VERIFIED / CORROBORATED (80%–90%)` $\rightarrow$ `sureness: "approved by developers"`
* `AUTO_EXTRACTED (85%)` $\rightarrow$ `sureness: "seen in code"`
* `DISPUTED (40%)` $\rightarrow$ `sureness: "AI guess"` *(Safe Query warns users that this column is unconfirmed!)*
* `label: "private"` $\rightarrow$ Safe Query automatically masks output values as `***`!

### Direction B — Optional Structural Discovery Without Passwords
Safe Query already includes the pre-seeded service role `knowledge-base-agent` (`isolated_safe_query/app/config/access_seed.yaml`). Using [`src/agentic_kb/plugins/safe_query_connector.py`](../src/agentic_kb/plugins/safe_query_connector.py), our Knowledge Base can call Safe Query's 5 deterministic templates (`list_objects`, `describe_table`, `get_definition`, `relationships`, `column_profile`) via `POST /v1/ask`—discovering new tables without ever touching raw database passwords.

---

## 4. How ANY Other Team Connects Their Own Agent in 10 Lines

If another team builds a brand-new SQL gateway, Reconciliation Agent, or Teams Bot, they do **not** need any code from `isolated_safe_query`. They connect in 2 ways:

### Option 1: Via MCP (Zero Custom HTTP Code — Claude / Foundry / LangGraph / Copilot)
Point their MCP client to `agentic_kb.interfaces.mcp_server` and call:
* `discover_relevant_assets(intent="margin trade watermarks")`
* `export_source_catalog(source="snowflake")`
* `resolve_business_term(term="STL")`

### Option 2: Via 10 Lines of Standard Python / HTTP (Any Language)
```python
import requests

KB_URL = "http://kb-service.internal:8095"

# 1. Discover only the 3-5 relevant tables & caveats (~450 tokens, 95% token savings)
ctx = requests.post(f"{KB_URL}/api/v1/context/discover-assets",
                    json={"intent": "duplicate margin trades"}).json()

# 2. Or pull the full verified table/column/PII-label/join catalog for a database source
catalog = requests.get(f"{KB_URL}/api/v1/catalog/export/sqlserver_trades").json()
```

---

## 5. Non-Clashing Local Port Map (Run Everything Together)

| System | Local Port | Purpose |
| :--- | :--- | :--- |
| **Apache Airflow** *(existing)* | `http://localhost:8080` | Pipeline scheduler |
| **Project 2: Safe Query API** | `http://localhost:8000` | SQL execution gateway (`/v1/ask`, `/mcp/`) |
| **Project 2: Safe Query Dashboard** | `http://localhost:8090` | Safe Query approvals & query monitor |
| **Project 1: Agentic Knowledge Base** | `http://localhost:8095` | Knowledge Compiler DAG, Kill Switch, Truth Lock & Catalog API |

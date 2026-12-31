# Step-by-Step Visual Flow Guide (Chunk-by-Chunk Walkthrough)

This document breaks the entire platform down into **7 bite-sized, sequential chunks**. Each chunk explains **What Goes In**, **What Happens Inside**, and **What Comes Out**, with its own focused diagram so anyone on the team can follow or extend a single piece easily.

---

## Chunk 1: The Big-Picture Problem & Two-Stage Solution
**Why this exists:** Downstream AI agents (like Text-to-SQL Copilots) should **never** read raw project files or guess across thousands of tables on every user prompt. We split **Knowledge Compilation (Upstream, Done Once per Update)** from **Context Lookup (Downstream, Runs in Milliseconds)**.

```mermaid
flowchart LR
    subgraph Upstream["Stage A: Compile & Govern Once"]
        R["Raw .md / .sql Files"] --> C["Agentic KB Compiler"]
        L["Collibra DB Catalog"] --> C
        H["5 Devs + Manager Truth"] --> C
    end

    C --> SNAP["Immutable Verified Snapshot (v001, v002 in Blob Storage)"]

    subgraph Downstream["Stage B: Query Thousands of Times Cheaply"]
        SNAP --> MCP["MCP & REST Context Server"]
        MCP -->|"~480 Tokens (96% Saved, 0% Hallucination)"| SQLAGENT["Downstream SQL / Support Agents"]
    end
```

---

## Chunk 2: Raw Input Ingestion, Delta Hashing & Security Firewall
**Module:** `src/agentic_kb/agents/compiler_dag.py` (Stage 1) + `src/agentic_kb/security/guardrails.py`

* **What Goes In:** Raw `.md` runbooks, `.sql` DDLs/queries, and `.py` scripts from `raw_files/` (or an Azure Blob input container).
* **What Happens:**
  1. **Secret Redactor** strips accidental passwords, bearer tokens, private keys, or connection secrets (`[REDACTED_SECRET]`).
  2. **Prompt Injection Scanner** neutralizes malicious instructions embedded inside documents and wraps text in `<untrusted_data>` boundaries.
  3. **SHA-256 Delta Check** compares file hashes against `ingested_files` so unchanged files are skipped automatically.
* **What Comes Out:** Sanitized, hash-tracked document payloads ready for lineage and entity extraction.

```mermaid
flowchart LR
    F["New/Edited .md or .sql File"] --> RED["1. Secret & Password Redactor"]
    RED --> INJ["2. Prompt Injection Neutralizer & XML Sandbox"]
    INJ --> HASH{"3. SHA-256 Changed?"}
    HASH -->|"No"| SKIP["Skip Re-Extraction (Save Compute)"]
    HASH -->|"Yes"| NEXT["Pass Clean Payload to Stage 2 & 3"]
```

---

## Chunk 3: Multi-Database Lineage Stitching (SQL Server + Oracle + Snowflake)
**Module:** `src/agentic_kb/plugins/collibra.py` + `src/agentic_kb/plugins/sql_lineage.py` + `compiler_dag.py` (Stages 2 & 3)

* **Why Collibra Alone Isn't Enough:** Collibra knows *intra-database* technical tables/views, **but** `.md` runbooks and Python runners (`snowflake_intraday_report.py`) hold the *cross-database glue* (e.g., reading a SQL template stored as a string inside SQL Server, rotating watermarks in Oracle, and running the query on Snowflake!).
* **What Happens:** Combines **Collibra technical metadata** + **`sqlglot` static SQL AST parsing** (0 LLM tokens, 0 DB execution) + **document glue extraction** into one unified cross-database property graph.

```mermaid
flowchart TD
    PY["Python Runner: snowflake_intraday_report.py"]
    SS1["SQL Server: T_REPORT_SCHEDULE_CFG"]
    SS2["SQL Server: T_REPORT_SQL_TEMPLATE (?1, ?2 SQL)"]
    ORA["Oracle: RPTDBO.RPT_WATERMARK_LOG (Watermarks)"]
    SF1["Snowflake: VAULT.VW_STL_INTRADAY_MARGIN"]
    SF2["Snowflake: VAULT.CORE_MARGIN_TRAN"]

    PY -->|"READS_SCHEDULE_FROM"| SS1
    PY -->|"EXECUTES_SQL_TEMPLATE_FROM"| SS2
    PY -->|"ROTATES_WATERMARK_IN"| ORA
    PY -->|"EXTRACTS_TRADES_FROM"| SF1
    SF1 -->|"READS_FROM (Collibra + sqlglot)"| SF2
```

---

## Chunk 4: Gap Detection, 5-Developer Conflict Arbitration & Manager 100% Lock
**Module:** `src/agentic_kb/agents/arbiter.py` + `src/agentic_kb/plugins/notifications.py`

* **What Happens When `.md` Files Don't Explain Something:**
  1. Compiler detects undefined acronyms/tables (e.g., `STL`, `ARC_BATCH`, `OPS`), marks them **`UNKNOWN (0%)`**, and emails/alerts all **5 Eligible Developers**.
  2. **1st Developer Replies:** Immediately unblocks candidate KB at **`80% DEV_VERIFIED`**.
  3. **2nd Developer Agrees:** Upgraded to **`90% CORROBORATED`**.
  4. **Another Developer Disagrees Later:** Neither overwrites the other! Entity shifts to **`40% DISPUTED`** (keeping both claims visible) and **auto-escalates an alert to the Manager**.
  5. **Manager Adjudicates:** Stamps **`100% MANAGER_LOCKED`**. A permanent shield blocks any future developer or LLM run from overwriting it.

```mermaid
flowchart TD
    GAP["Undefined Term/Table Spotted in .md (0% UNKNOWN)"] --> ALERT["Alerts All 5 Eligible Developers"]
    ALERT --> DEV1["1st Dev Answers -> DEV_VERIFIED (80%)"]
    DEV1 --> CHECK{"Later Dev Input?"}
    CHECK -->|"Same Meaning"| CORR["CORROBORATED (90%)"]
    CHECK -->|"Contradicts ('No, that's wrong!')"| DISP["DISPUTED (40%) — Keeps Both Claims"]
    DISP --> ESC["Auto-Escalates Side-by-Side Diff to Manager"]
    ESC --> LOCK["MANAGER_LOCKED (100% Canonical Truth)"]
    LOCK --> SHIELD["Permanent Shield: Future Dev/LLM Overrides Blocked (HTTP 403)"]
```

---

## Chunk 5: Immutable Blob Snapshot Versioning (`v001`, `v002`, `v003`) & 1-Second Rollback
**Module:** `src/agentic_kb/storage/blob_store.py`

* **Why We Don't Need Git for KB Data:** Every compilation writes a self-contained folder (`v001/`, `v002/`, `v003/`) in **Azure Blob Storage** (or local disk during dev) containing human-readable **Atomic Knowledge Cards (`cards/*.md`)**, `graph_snapshot.json`, `manifest.json`, and a portable `index.sqlite` hybrid search + graph engine.
* **Production Isolation:** Candidate developer builds write `v002 (EXPERIMENTAL_PENDING_REVIEW)` while **`registry.json` keeps pointing `"production_version": "v001"`**. Promoting or rolling back is an atomic 1-second pointer swap in `registry.json`.

```mermaid
flowchart LR
    REG["Blob Storage: registry.json (production_version = v001)"]
    V1["Folder v001/ (STATUS: PRODUCTION_GOOD)"]
    V2["Folder v002/ (STATUS: EXPERIMENTAL_PENDING_REVIEW)"]

    REG ==>|"Active Pointer Served to Downstream Agents"| V1
    REG -.->|"Staged Candidate Awaiting Manager Approval"| V2
```

---

## Chunk 6: Downstream Agent Pre-SQL Lookup, Loop Engineering & Session Scratchpad
**Module:** `src/agentic_kb/agents/query_agent.py` + `loop_engine.py` + `context_engineer.py` + `mcp_server.py`

* **How Downstream Agents & Developers Query It:**
  Every query passes through the **Prompt Injection Firewall**, then executes a bounded **4-Step Agentic Loop (`PLAN -> ACT -> OBSERVE -> CRITIQUE`)** within a strict token budget (~900 tokens max):
  - **Found in Production Snapshot:** Returns exact tables, dialect, lineage, caveats, citations, and confidence (`80%–100%`).
  - **Not Found (`0% UNKNOWN`):** Refuses to hallucinate; asks user if they want to provide a **Temporary Session Hint**.
  - **Temporary Session Hint (`20% Confidence`):** Stored strictly under `session_id` in `ephemeral_sessions`—never touches other sessions or Production KB!

```mermaid
flowchart TD
    Q["Question or Pre-SQL Lookup"] --> FW{"Prompt Injection Safe?"}
    FW -->|"Unsafe"| BLK["Block Immediately (0% Guardrail)"]
    FW -->|"Safe"| LOOP["Bounded Loop: Plan -> Hybrid Search -> 2-Hop Lineage -> Critique"]
    LOOP --> KNOWN{"Verified in Active Prod Snapshot?"}
    KNOWN -->|"Yes"| ANS["Return Minimal Context Packet (~480 Tokens, 80%-100% Confidence)"]
    KNOWN -->|"No"| SESS{"Exists in This User's Temp Session?"}
    SESS -->|"Yes"| TEMP["Return Scoped Answer (Explicitly Flagged 20% UNVERIFIED)"]
    SESS -->|"No"| IDK["Return Honest 'I Don't Know' (0%) + Offer Temp Teaching"]
```

---

## Chunk 7: Manager Airflow-Style Live DAG & Global Emergency Kill Switch
**Module:** `src/agentic_kb/storage/state_db.py` + `interfaces/api.py` + `airflow/dags/agentic_kb_compiler_dag.py`

* **Live Observability:** Every pipeline stage transitions visually (`Grey Queued` -> `Pulsing Light Green Running` -> `Dark Green Success` / `Amber Awaiting Human` / `Red Failed`) both in our **Manager Web Command Center** and via the included **Apache Airflow DAG**.
* **Two-Tier Emergency Kill Switch:**
  - `FREEZE_BUILD`: Stops active compilations, LLM calls, and email alerts while keeping the last safe Production KB online.
  - `KILL_ALL`: Halts everything and immediately trips an `HTTP 503` circuit breaker across MCP, REST API, and Chat.

```mermaid
flowchart LR
    MGR["Manager Command Center"] --> KS{"Kill Switch State"}
    KS -->|"ACTIVE"| OK["Builds & Downstream MCP/API Operating Normally"]
    KS -->|"FREEZE_BUILD"| FRZ["DAG Builds & Alerts Blocked (503) | Prod KB Reads Stay Live (200)"]
    KS -->|"KILL_ALL"| STOP["All Pipelines + MCP + REST + Chat Immediately Halted (503)"]
```

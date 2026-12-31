# Production-Grade Agentic Knowledge Base & Context Platform

> [!IMPORTANT]
> **Core Mission:** Build, govern, and serve a **verified, cross-database enterprise context layer** (spanning **SQL Server, Oracle, and Snowflake**) so that **any downstream AI agent—before writing a single SQL query or answering a business question—can ask *"Where do I look?"*, *"What does this table or domain term mean?"*, and *"How are these objects linked?"*** with minimal token cost, millisecond latency, and zero hallucination.

---

## 1. End-to-End Production Architecture Overview

To stay **100% Free & Open-Source (FOSS)** today while deploying cleanly onto **Azure Container Apps + Azure Blob Storage** later, the platform separates **Control Plane Operations**, **Knowledge Compilation Pipelines**, **Immutable Versioned Storage**, and **Dual Consumption Interfaces (Human UI + Agent MCP/API)**.

```mermaid
flowchart TD
    subgraph Inputs["1. Knowledge & Lineage Inputs"]
        RAW["raw_files/ (.md KT Docs, SQL, Scripts)"]
        COL["Collibra Lineage Plugin (SQL Server, Oracle, Snowflake)"]
        HUM["Human Tribal Input (X Eligible Devs & Manager)"]
    end

    subgraph ControlPlane["2. Orchestration, DAG & Governance Control Plane"]
        DAG["Pipeline DAG Engine (Pending -> Light Green -> Dark Green / Red)"]
        KILL["Global Emergency Kill Switch (Circuit Breaker)"]
        ARB["Claim & Conflict Arbitrator (Dev Consensus -> Manager Hard-Lock)"]
        NOTIFY["Alert & Email Dispatcher (Ambiguity Tickets & Conflict Escalations)"]
    end

    subgraph Compiler["3. Hybrid Knowledge Compiler Workers"]
        PARSER["Deterministic SQL AST Parser (sqlglot: T-SQL, Oracle, Snowflake)"]
        EXTRACT["LLM Semantic Extractor (Ollama Local -> Enterprise LLM API)"]
        GAP["Ignorance & Gap Detector (Flags Unknown Terms & Tables)"]
    end

    subgraph Storage["4. Storage Layer (Local Disk -> Azure Blob Storage + State DB)"]
        STATE["Operational State Store (PostgreSQL / SQLite-WAL: Runs, Tickets, Claims, Kill-Switch)"]
        BLOB["Immutable Versioned KB Snapshots in Blob Storage (v1, v2-Prod, v3-Experimental)"]
        INDEX["Compiled Snapshot Bundle: Knowledge Cards + Portable Graph + Hybrid Vector/BM25 Index"]
    end

    subgraph Serving["5. Serving & Interfaces (Protected by Kill Switch)"]
        MCP["MCP Server & REST API (For Downstream Query-Writing Agents)"]
        DEVUI["Developer Chat & Context Teaching Portal"]
        MGRUI["Manager Command Center (Live Color DAG, Kill Switch, Truth Lock, Version Rollback)"]
    end

    RAW --> DAG
    COL --> DAG
    HUM --> DEVUI
    HUM --> MGRUI

    DAG --> PARSER
    DAG --> EXTRACT
    PARSER --> GAP
    EXTRACT --> GAP
    GAP --> NOTIFY
    GAP --> ARB
    ARB --> STATE
    ARB --> BLOB
    BLOB --> INDEX

    KILL -.->|"Halts"| DAG
    KILL -.->|"Trips Circuit Breaker"| MCP
    KILL -.->|"Freezes Writes"| DEVUI

    INDEX --> MCP
    INDEX --> DEVUI
    STATE --> MGRUI
    STATE --> DEVUI
```

---

## 2. Core AI Engineering Concepts Implemented Modularly

1. **Context Engineering (`src/agentic_kb/agents/context_engineer.py`):**
   - Treats the LLM context window like scarce RAM rather than a raw file dump.
   - Pre-compiles raw `.md` files, SQL ASTs, Collibra metadata, and verified developer claims into **Atomic Knowledge Cards** with explicit bidirectional graph links.
   - Executes **Token-Budgeted Subgraph Assembly** (Hybrid FTS/BM25 + Semantic Vector Scoring + Multi-Hop Lineage Expansion) and computes live **Token Savings %** vs. raw corpus injection.
2. **Loop Engineering (`src/agentic_kb/agents/loop_engine.py`):**
   - Implements bounded, observable **Plan -> Act -> Observe -> Critique/Verify -> Escalate** agent loops with strict max-step caps, per-iteration Kill-Switch checks, self-verification of provenance citations, and automatic epistemic abstention (`0% UNKNOWN`) when evidence falls below confidence thresholds.
3. **Prompt Injection & AppSec Guardrails (`src/agentic_kb/security/guardrails.py`):**
   - Multi-layer **Prompt Injection Detector**, XML Data-Delimiter Sandboxing (`<untrusted_data>`), automated **Credential/Secret Redaction**, static zero-execution SQL inspection, strict **Role-Based Access Control (RBAC)**, and an **Immutable Audit Trail**.
4. **Hierarchy-of-Trust Claim Arbitration (`src/agentic_kb/agents/arbiter.py`):**
   - Bi-temporal immutable **Claims Ledger**: `0% Unknown` -> `10%–30% Ephemeral Session Scratchpad` -> `80% 1st-of-X Dev Verified` -> `90% Peer Corroborated` -> `40% Disputed (Peer Contradiction -> Auto-Escalates to Manager)` -> `100% Manager Hard-Locked` (permanently shielded from future overrides).

---

## 3. Manager Command Center: Airflow-Style Live DAG & Global Kill Switch

```mermaid
flowchart LR
    S1["1. Raw File & Hash Scan"] --> S2["2. SQL AST & Collibra Lineage Sync"]
    S2 --> S3["3. Agentic Entity & Claim Extraction"]
    S3 --> S4["4. Gap & Conflict Detection"]
    S4 --> S5["5. Human Review / Alert Gate"]
    S5 --> S6["6. Compile & Validate KB Bundle (vNext)"]
    S6 --> S7["7. Promote Snapshot to Blob Registry"]
```

* **Node Colors:** `Grey (QUEUED)` -> `Light Green Pulsing (RUNNING)` -> `Dark Green (SUCCESS)` / `Amber (AWAITING_HUMAN)` / `Red (FAILED / KILLED)`.
* **Global Kill Switch:**
  * `ACTIVE`: Normal operation.
  * `FREEZE_BUILD`: Stops running DAG builds, LLM calls, and outgoing alerts; downstream agents continue reading the last safe Production KB snapshot.
  * `KILL_ALL`: Immediately halts all pipelines **and** trips the MCP/REST/Chat circuit breaker (`HTTP 503 Halted by Manager`).

---

## 4. Governance & Claim Lifecycle State Machine

```mermaid
stateDiagram-v2
    [*] --> Unknown_0pct: Term or Table missing in .md & Collibra
    Unknown_0pct --> TempSession_20pct: User gives temporary hint in Chat (Session-only!)
    Unknown_0pct --> TicketSent: Auto-alerts X Eligible Developers
    TicketSent --> DevVerified_80pct: 1st Eligible Dev answers (Unblocks vNext!)
    DevVerified_80pct --> Corroborated_90pct: 2nd Dev gives matching meaning
    DevVerified_80pct --> Disputed_40pct: Another Dev disagrees ("No, that's wrong!")
    Corroborated_90pct --> Disputed_40pct: Another Dev challenges meaning
    Disputed_40pct --> ManagerLocked_100pct: Escalated to Manager -> Manager picks final truth
    DevVerified_80pct --> ManagerLocked_100pct: Manager directly approves & locks
    ManagerLocked_100pct --> [*]: Permanently Protected (No Dev or LLM can override)
```

---

## 5. End-to-End Sequence Flows

### Flow A: Ingestion, Peer Conflict & Manager Canonical Lock
```mermaid
sequenceDiagram
    autonumber
    actor Dev1 as Eligible Dev 1
    actor Dev2 as Eligible Dev 2
    actor Mgr as Manager (Final Authority)
    participant Raw as raw_files/ & Collibra
    participant DAG as DAG Compiler Worker
    participant State as Claims & Control DB
    participant Blob as Blob Storage (v1..vN)

    Raw->>DAG: Trigger Run (New/Updated .md or SQL)
    DAG->>DAG: Parse SQL AST (sqlglot) + Merge Collibra Lineage
    DAG->>DAG: Agentic Extraction Loop Spots Unknown Term / Table Gap
    DAG->>State: Open Ambiguity Ticket (Status: UNKNOWN, 0%)
    State-->>Dev1: Alert X Eligible Devs
    State-->>Dev2: Alert X Eligible Devs
    Dev1->>State: Submits Definition A
    State->>DAG: Compile Candidate Snapshot (DEV_VERIFIED, 80%)
    Dev2->>State: Submits Contradicting Definition B
    State->>State: Conflict Detected -> Status: DISPUTED (40%)
    State-->>Mgr: Escalate Side-by-Side Dispute to Manager
    Mgr->>State: Locks Canonical Truth (100% MANAGER_LOCKED)
    State->>DAG: Compile Verified Snapshot & Promote in registry.json
```

### Flow B: Downstream Agent Pre-SQL Context Discovery & Zero-Hallucination Abstention
```mermaid
sequenceDiagram
    autonumber
    actor Agent as Downstream Agent / Dev Chat
    participant Gate as MCP & API Gateway (Kill-Switch + Guardrails)
    participant Snap as Active Production Snapshot
    participant Sess as Ephemeral Session Scratchpad

    Agent->>Gate: Query domain term, table meaning, or trade lineage
    Gate->>Gate: Check Kill Switch & Prompt Injection Guardrails
    Gate->>Snap: Subgraph & Hybrid Context Lookup
    alt Verified in Production KB
        Snap-->>Gate: Minimal Subgraph + Table Context + Lineage + Citations
        Gate-->>Agent: Token-Optimized Context Packet (80%-100% Confidence)
    else Unknown / Missing
        Snap-->>Gate: Not Found (0% Confidence)
        Gate-->>Agent: "I don't know. Tell me temporarily for this session if you know."
        Agent->>Gate: Provides temporary session explanation
        Gate->>Sess: Store isolated to session_id (20% Confidence)
        Sess-->>Agent: Scoped answer explicitly marked UNVERIFIED (20%)
    end
```

---

## 6. AI Engineering vs. DevOps Responsibility Boundary

| Area | AI Engineering (Inside Containers — Our Code) | DevOps / Platform Infra (Outer Shell) |
| :--- | :--- | :--- |
| **Networking** | Configurable env-var endpoints (`LLM_BASE_URL`, `COLLIBRA_BASE_URL`, `BLOB_BACKEND`); zero hardcoded IPs. | Corporate VPN, Azure VNet, Private Endpoints, firewall rules. |
| **Identity & Auth** | RBAC enforcement (`DOWNSTREAM_AGENT`, `VIEWER`, `ELIGIBLE_DEV`, `MANAGER`) & immutable audit logs. | Service Identity / Managed Identity provisioning & SSO/JWT gateway headers. |
| **Storage** | Immutable snapshot compiler (`v001..vN`), `registry.json` atomic pointer swap, 1-second rollback. | Azure Blob container & persistent state volume provisioning. |
| **Security** | Prompt injection firewall, secret redaction, static AST SQL parsing (zero execution), non-root Dockerfile. | Key Vault secret injection, TLS termination, ACR image scanning. |

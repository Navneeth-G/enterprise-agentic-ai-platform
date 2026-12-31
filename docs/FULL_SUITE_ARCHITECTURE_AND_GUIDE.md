# Enterprise Agentic AI Full Suite — Architecture & Manager/Tech-Lead Guide

## 1. Executive Overview

This platform solves all five operational pain points documented in **`docs/requirements/enterprise_problem_statement.md`** using **seven independent, plug-and-play blocks** connected strictly over **HTTP REST + MCP** on a private network (zero shared databases, zero cross-block Python imports).

```mermaid
flowchart TB
    U["Engineer / Support / Manager<br/>(VPN + One Place to Go)"] --> B7["Block 7: Enterprise Unified Orchestrator<br/>:8100 (Chat + Waiting for You + Global Kill Switch)"]
    A["Airflow / Control-M / dbt / FTP Alerts"] --> B5["Block 5: Missed Report Monitor (3.4)<br/>:8103 (Storm Dedup + synthetic_demo_runbook Matrix)"]

    B7 -->|HTTP REST / MCP| B1["Block 1: Knowledge Base & Lineage (3.1)<br/>:8095 (Snapshots + Collibra + 5-Dev/Manager Lock)"]
    B7 -->|HTTP REST / MCP| B3["Block 3: Reconciliation Agent (3.2)<br/>:8101 (Snowflake vs Oracle/SQL Server Parity)"]
    B7 -->|HTTP REST / MCP| B4["Block 4: Trade Publication Investigator (3.3)<br/>:8102 (7-Step Playbook + Evidence Packs)"]
    B7 -->|HTTP REST / MCP| B5
    B7 -->|HTTP REST / MCP| B6["Block 6: Client Report Registry (3.5)<br/>:8104 (Unified Catalog + Approval + Rollback)"]

    B3 -.->|Optional HTTP| B1
    B3 -.->|Optional HTTP| B2["Block 2: Isolated Safe Query<br/>:8000 API/MCP | :8090 UI (Read-Only + PII Mask)"]
    B4 -.->|Optional HTTP| B1
    B5 -.->|Optional HTTP| B1
    B6 -.->|Optional HTTP| B1
    B2 -.->|Live Catalog Bridge| B1
```

## 2. How Each Use Case Is Solved

| Problem Statement | Block | What Changed From Manual Today | Safety Gate |
| --- | --- | --- | --- |
| **3.1** Knowledge scattered across developers & no written lineage | **Block 1** (`:8095`) | Drop raw `.md`/`.sql`/`.py` files; DAG compiles versioned cards, FTS5+vector index, cross-DB `sqlglot` lineage, Collibra plugin, semantic paraphrase cache | 5-dev peer arbitration + **Manager immutable truth lock** (`100%`) |
| **Safe Execution** Need safe read-only SQL without credential risk | **Block 2** (`:8000` / `:8090`) | Parameterized read-only templates, hard row caps, PII masking, pulls verified catalog live from Block 1 | Zero-trust read-only DB role; falls back to YAML if KB offline |
| **3.2** Snowflake vs SQL Server / Oracle results do not match | **Block 3** (`:8101`) | Automated counts, duplicate keys, numeric totals, key & column diffs; classifies Oracle `''` vs `NULL`, `VAULT_LOAD_TIMESTAMP_UTC` replay, UTC/CST cutoff & rounding | Read-only SQL fix preview only; **developer review ticket**; SHA-256 evidence pack |
| **3.3** Trades or accounts not published | **Block 4** (`:8102`) | 7-step playbook (Resolve ID → Data Arrival → Workflow → Eligibility → Sign-offs → PARTY_REF/INSTR_REF → Pub Log) | Grounding check; `"cause not determined"` (`0%`) if incomplete; **ServiceNow draft requires approval** |
| **3.4** Client report missed | **Block 5** (`:8103`) | Ingests Airflow/Control-M/dbt/FTP alerts, deduplicates alert storms, diagnoses all 7 `synthetic_demo_runbook.md` failure modes | **`safe_to_blind_resend: false`** always; human-approved recovery/rerun |
| **3.5** Many clients, many different reports; manual pause/resume | **Block 6** (`:8104`) | Single unified catalog with format, frequency, schedule, channels, owners, dry-run KB impact check, immutable version history | **All changes (`ONBOARD`/`MODIFY`/`PAUSE`/`RESUME`/`DISABLE`) wait for approval** + Manager rollback |
| **"One Place to Go"** (`target workflow`) | **Block 7** (`:8100`) | Single chat auto-routing to Blocks 1–6 + consolidated **"Waiting for You"** approval inbox + Live Block Health Grid | Security firewall + RBAC + **Global Kill Switch broadcast** |

## 3. Block Isolation & Plug-and-Play Guarantee

Every block in `blocks/` contains **only its own self-contained source code**:
- Own `Dockerfile` (runs as non-root `appuser`)
- Own `requirements.txt` & `pytest.ini` & `tests/`
- Own `config.py` (12-factor environment variables)
- Own `security.py` (prompt-injection firewall, secret redaction, RBAC)
- Own SQLite-WAL state DB (swap to Azure Database for PostgreSQL later with zero contract changes)
- Own **FastAPI REST** + **FastMCP** server interfaces
- **Graceful degradation**: If Block 1 (KB) or Block 2 (Safe Query) is offline, Blocks 3–6 still start, pass health checks, and run cleanly!

## 4. Enterprise Deployment (Azure Container Apps — Private VNet Only)

| Responsibility | AI Engineering (Delivered Here) | DevOps / Platform Team (Enterprise Rollout) |
| --- | --- | --- |
| Networking | Internal HTTP env vars (`KB_URL`, `RECON_URL`, etc.), zero hardcoded IPs | Private VNet, internal-only Azure Container Apps ingress (no public internet) |
| Identity & Secrets | Zero secrets in code/logs/evidence; RBAC headers enforced on every mutating endpoint | Entra ID SSO, Managed Identity, Azure Key Vault |
| Storage | Local filesystem / SQLite-WAL adapters behind clean interfaces | Azure Blob Storage (snapshots/evidence) + managed PostgreSQL |
| LLM Provider | Hot-swappable `LLM_PROVIDER` env var (`ollama`, `gemini`, `claude`, `openai`, `copilot`/`azure_openai`, `hybrid_auto`) | Approve enterprise Copilot / Azure OpenAI endpoint inside VNet |
| Safety & Audit | Prompt firewall, PII redaction, SHA-256 JSONL evidence packs, audit logs, Kill Switch | Centralized Log Analytics / SIEM export & alerting |

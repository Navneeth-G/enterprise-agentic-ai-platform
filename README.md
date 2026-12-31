# Enterprise Agentic AI Platform — Complete Plug-and-Play Block Suite

A **100% Free & Open-Source (FOSS)**, Dockerized, **block-by-block Agentic AI platform** built to solve every problem in `docs/requirements/enterprise_problem_statement.md` (Sections **3.1 – 3.5**) and realize `docs/requirements/enterprise_target_workflow.md`.

Every block is **strictly isolated** — **zero cross-block Python imports**, independent SQLite/WAL state, independent `pytest` suite, independent `Dockerfile`, and open **HTTP REST + MCP** contracts. Any future team can copy **one single folder** and adopt just that block in their own project.

---

## Live URLs (Local Docker Suite)

| Block | URL | Use Case |
| --- | --- | --- |
| **Block 7 — Unified Enterprise Data Support Portal ("One Place to Go")** | **http://localhost:8100** | All (3.1 – 3.5) |
| **Block 1 — Knowledge Base & Lineage Command Center** | **http://localhost:8095** | **3.1** Scattered Knowledge |
| **Block 2 — Isolated Safe Query (API/MCP / UI)** | `:8000` / `:8090` *(separate compose)* | Read-Only Execution Barrier |
| **Block 3 — Cross-DB Reconciliation Agent** | http://localhost:8101/docs | **3.2** Snowflake vs Legacy Mismatch |
| **Block 4 — Trade & Account Publication Investigator** | http://localhost:8102/docs | **3.3** Unpublished Trades/Accounts |
| **Block 5 — Missed Client Report & Pipeline Monitor** | http://localhost:8103/docs | **3.4** Missed Client Reports |
| **Block 6 — Client Report Registry & Lifecycle Governance** | http://localhost:8104/docs | **3.5** Many Clients, Many Reports |

---

## Pick-Any-Block Selection Matrix

| If a team needs... | Copy this folder only | Host Port | Standalone Run |
| --- | --- | --- | --- |
| Table meanings, cross-DB lineage, Collibra & 5-dev/Manager governance | `src/agentic_kb/` (+ root `Dockerfile`) | `:8095` | `docker compose up --build` |
| Read-only SQL execution with row caps & PII masking | `isolated_safe_query/` | `:8000` / `:8090` | `cd isolated_safe_query && docker compose up` |
| Snowflake vs Oracle / SQL Server parity & mismatch explanation | `blocks/reconciliation_agent/` | `:8101` | `docker build -t agentic-recon . && docker run -p 8101:8080 agentic-recon` |
| 7-step investigation for unpublished trades or accounts | `blocks/trade_publication_investigator/` | `:8102` | `docker build -t agentic-tradepub . && docker run -p 8102:8080 agentic-tradepub` |
| Proactive missed-report alerts, storm dedup & `synthetic_demo_runbook.md` matrix | `blocks/report_monitor_agent/` | `:8103` | `docker build -t agentic-monitor . && docker run -p 8103:8080 agentic-monitor` |
| Unified client report catalog + human-approved pause/resume/onboard | `blocks/client_report_registry/` | `:8104` | `docker build -t agentic-registry . && docker run -p 8104:8080 agentic-registry` |
| Single chat portal + "Waiting for You" inbox + Global Kill Switch | `blocks/unified_orchestrator/` | `:8100` | `docker build -t agentic-portal . && docker run -p 8100:8080 agentic-portal` |

---

## Quick Start (Full Suite in Docker)

```powershell
# Build & launch Blocks 1, 3, 4, 5, 6, 7 on a private Docker network
docker compose -f docker-compose.suite.yml up -d --build

# Run full live end-to-end verification across all use cases 3.1 - 3.5
.\verify_all_blocks.ps1
```

## Run All Automated Tests

```powershell
# Block 1 (KB — 12 tests)
docker compose -f docker-compose.suite.yml run --rm agentic-kb pytest -v tests
# Block 3 (Reconciliation)
docker compose -f docker-compose.suite.yml run --rm reconciliation-agent pytest -v
# Block 4 (Trade Publication Investigator)
docker compose -f docker-compose.suite.yml run --rm trade-pub-investigator pytest -v
# Block 5 (Report Monitor)
docker compose -f docker-compose.suite.yml run --rm report-monitor-agent pytest -v
# Block 6 (Client Report Registry)
docker compose -f docker-compose.suite.yml run --rm client-report-registry pytest -v
# Block 7 (Unified Portal & Router)
docker compose -f docker-compose.suite.yml run --rm unified-orchestrator pytest -v
```

## Core Safety & Enterprise Guardrails (Every Block)

- **No Production Mutations:** Read-only analysis only. All SQL fixes, ServiceNow tickets, report reruns, and pause/resume/onboard changes require **explicit human approval**.
- **Anti-Hallucination & Grounding:** `"cause not determined"` / `0%` abstention when evidence is missing; SHA-256 JSONL evidence packs on disk.
- **Security:** Prompt-injection firewall, secret/credential redaction, RBAC (`DOWNSTREAM_AGENT` / `VIEWER` / `ELIGIBLE_DEV` / `MANAGER`), **Global Kill Switch** broadcast from Block 7.
- **Cloud-Ready (Private VNet):** 12-factor env vars, zero public internet exposure required, ready for **Azure Container Apps + Azure Blob Storage**, hot-swappable LLM (`ollama`, `gemini`, `claude`, `openai`, `copilot`/`azure_openai`, `hybrid_auto`).

See **[docs/FULL_SUITE_ARCHITECTURE_AND_GUIDE.md](docs/FULL_SUITE_ARCHITECTURE_AND_GUIDE.md)** and **`handover/`** for manager-ready PDF/DOCX explainers.

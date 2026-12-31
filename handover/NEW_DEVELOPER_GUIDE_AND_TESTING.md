# New Developer Onboarding & Testing Guide
**Project:** Agentic AI Knowledge Base & Pre-SQL Context Platform  
**Reading Time:** 3 Minutes | **Goal:** Understand, run, and verify the project without getting overwhelmed.

---

## 1. What Is This Project? (In Plain English)

When downstream AI agents (such as the Enterprise Data Support Agent or SQL Copilots) try to answer questions across **SQL Server, Oracle, and Snowflake**, reading raw documents and full database schemas on every prompt wastes tokens, is slow, and causes hallucinations.

This project solves that in **two simple steps**:
1. **Build & Govern Knowledge Once:** It reads raw `.md` and `.sql` files from `raw_files/` + **Collibra** database lineage, asks our **5 Eligible Developers** for help when terms are missing, lets the **Manager** lock final definitions (`100%`), and saves **versioned Knowledge Snapshots (`v001`, `v002`...)** in Blob Storage.
2. **Serve Exact Context Fast:** Downstream AI agents call our **MCP / REST Server** before writing SQL and receive only the exact ~450 tokens of verified tables, joins, and caveats (**~95% token savings**, **0% guessing**).

---

## 2. About `raw_files/synthetic_demo_runbook.md` and `raw_files/synthetic_architecture_notes.md`

| File in `raw_files/` | What It Teaches the Knowledge Base |
| :--- | :--- |
| **`synthetic_demo_runbook.md`** *(OPS STL Intraday Reporting KT)* | Cross-database production workflow connecting **SQL Server** (`T_REPORT_SCHEDULE_CFG`, `T_REPORT_SQL_TEMPLATE`), **Oracle** (`RPTDBO.RPT_WATERMARK_LOG` watermarks), **Snowflake** (`EDGE` data vault), `snowflake_intraday_report.py`, and duplicate/replay caveats. |
| **`synthetic_architecture_notes.md`** *(DataPlatform AI Support Agent Architecture)* | Downstream Enterprise Data Support Agent rules, Snowflake metadata tables (`SQL_AGENT_META`: `QUERY_LIBRARY`, `SCHEMA_DOCS`, `OBJECT_LINEAGE`, `OBJECT_MAPPING`, `CASE_HISTORY`), read-only query gateway rules, and domain terms (`DMS`, `PARTY_REF`, `INSTR_REF`). |

* **Are these two files enough right now?** **Yes — 100% sufficient** for testing every feature, onboarding developers, and running full demos.
* **What to add later for live production:** Drop actual `.sql` view DDL exports (`CREATE VIEW ...`) and verified starter SQL scripts into `raw_files/` (zero code changes needed).

---

## 3. How to Test & Know Everything Is Working (2 Easy Ways)

### Way A — The 1-Command Automated Scorecard (Recommended First Step)
1. Open **Docker Desktop** and wait until it says *Engine running*.
2. Open PowerShell in the project root folder and run **one command**:
   ```powershell
   .\verify_project.ps1
   ```
   *(On Mac/Linux/WSL, run: `bash verify_project.sh`)*

**How you know it is working properly:** You will see **all 6 green `[PASS]` lines**:
* `[PASS] 1/6` — All 7 automated unit & integration tests (`pytest`) passed.
* `[PASS] 2/6` — Live server is healthy on `http://localhost:8095` and compiled snapshot `v001`+.
* `[PASS] 3/6` — Pre-SQL Discovery achieved **>80% token savings** (~95% typical).
* `[PASS] 4/6` — Zero-Hallucination check returned **`0% Confidence ("I don't know")`** on an unknown term.
* `[PASS] 5/6` — Prompt Injection Security Firewall blocked a simulated jailbreak attack.
* `[PASS] 6/6` — Downstream MCP Server tools (`5 tools`) are online.

---

### Way B — 5-Minute Visual Browser Checklist (`http://localhost:8095`)
Open **http://localhost:8095** in your browser and try these **5 quick checks**:

| Check # | Where to Click | What You Should See (Proof It Works) |
| :--- | :--- | :--- |
| **1. Live Pipeline DAG** | **Tab 1 (Manager Command Center)** | 7 horizontal pipeline boxes colored **Dark Green** (completed) and **Amber** on Stage 5 (waiting for human answers on undefined acronyms). Click any box to see its logs. |
| **2. Zero Hallucination (`0%`)** | **Tab 2 (Developer Chat)** -> Click *"Sample: Unknown Term (0%)"* | The bot refuses to guess what `STL` means and clearly shows **`Confidence: 0%` ("I don't know")**. |
| **3. Temporary Session (`20%`)** | **Tab 2 (Developer Chat)** -> Click *"Sample: Teach Temp Session (20%)"* | Stores your hint **only for your current chat session** tagged **`Confidence: 20%`** without polluting Production KB. |
| **4. Dev Conflict & Manager Lock** | **Tab 2** -> Answer `term:STL` as *Dev #1*, then switch top-right dropdown to *Dev #2* and give a different answer | Status turns **`DISPUTED (40%)`** and alerts the Manager. Switch dropdown to **Manager** on **Tab 1** and click **Apply 100% Manager Hard-Lock** -> locked permanently! |
| **5. Pre-SQL & Kill Switch** | **Tab 3 (MCP Playground)** -> Click *"Demo: Validate SQL & Caveats"*, then test **KILL ALL** on **Tab 1** | Playground returns exact table meanings + `VALID_FROM` warning. Clicking **KILL ALL** turns banner Red and blocks all queries (`HTTP 503`) until you click **Resume Normal**. |

---

## 4. Simple Folder Map (Where Everything Lives)

Don't try to read every file at once—each folder does **one clear job**:

* `raw_files/` — Put project `.md` docs and `.sql` scripts here (`synthetic_demo_runbook.md`, `synthetic_architecture_notes.md`).
* `src/agentic_kb/ports.py` — **Start here if extending code!** Plug-and-play interfaces for swapping LLMs (Ollama / Azure OpenAI), Catalogs (Collibra), Blob Storage, or Email/Teams alerts.
* `src/agentic_kb/agents/` — The AI brain: 7-stage compiler (`compiler_dag.py`), bounded agent loop (`loop_engine.py`), token-saving context builder (`context_engineer.py`), developer conflict arbiter (`arbiter.py`), and hot-swappable tool registry (`tool_registry.py`).
* `src/agentic_kb/security/` — Prompt-injection firewall, secret redactor, and role permissions (`guardrails.py`, `rbac.py`).
* `src/agentic_kb/interfaces/` — FastAPI backend (`api.py`), MCP server (`mcp_server.py`), and Web UI (`web/index.html`).
* `tests/test_end_to_end.py` — 7 automated end-to-end tests covering every single feature.

---

## 5. Everyday Commands Cheat Sheet

| What You Want to Do | Command |
| :--- | :--- |
| **Start the app** | `docker compose up -d` *(then open `http://localhost:8095`)* |
| **Run full automated verification** | `.\verify_project.ps1` |
| **Run only pytest inside Docker** | `docker compose run --rm agentic-kb pytest -v` |
| **View live container logs** | `docker logs -f agentic-kb-platform` |
| **Stop the app cleanly** | `docker compose stop` |

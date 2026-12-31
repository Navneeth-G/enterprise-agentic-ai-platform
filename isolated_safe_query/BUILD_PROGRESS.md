# Safe Query: Build Progress

This file says what is built, what is next, and every decision made while building, with the reason. A new chat can continue from here.

**How to continue in a new chat:** read `SAFE_QUERY_ARCHITECTURE.md`, `SAFE_QUERY_BUILD.md` and this file, then carry on with the milestone marked **Next**.

**Where it stands (Dec 21, 2026):** all 14 milestones of the build plan are built and tested in Docker (part 1 and part 2). Last full run: 256 of 256 tests passed, after the two dashboard fixes (see Decisions). Nothing is marked Next. Left out on purpose: Snowflake and Azure OpenAI (they need real accounts). The open questions for the company (build notes) are still open; the local stand-ins are listed under Decisions.

## How to run

All in Docker. From the project folder, in PowerShell:

```powershell
docker compose up -d
```

```powershell
docker compose run --rm tests
```

Test results are saved in `test_reports/` as evidence (architecture section 24).

## Milestones

| # | Milestone | Status |
| --- | --- | --- |
| 1 | Sample SQL Server, made-up data, read-only login | Done (Dec 21, 2026) |
| 2 | First connector and the guardrails, traces | Done (Dec 21, 2026) |
| 3 | Masking, final PII check, audit log, limits | Done (Dec 21, 2026) |
| 4 | Ready-made templates and secret scan | Done (Dec 21, 2026) |
| 5 | Front door: MCP and web API, stand-in sign-in, contract | Done (Dec 21, 2026) |
| 6 | LangGraph flow, four main agents, Langfuse, catalog, 20 test questions | Done (Dec 21, 2026) |
| 7 | Explainer, Label helper, feedback loop | Done (Dec 21, 2026) |
| 8 | Oracle | Done (Dec 21, 2026) |
| 9 | Query Monitor and stop buttons, Ops helper | Done (Dec 21, 2026) |
| 10 | Control dashboard | Done (Dec 21, 2026) |
| 11 | Roles and change switches | Done (Dec 21, 2026) |
| 12 | Change flow | Done (Dec 21, 2026) |
| 13 | Approvals | Done (Dec 21, 2026) |
| 14 | Backups | Done (Dec 21, 2026) |
| later | Snowflake | Skipped: needs a real company or trial account. Can't run locally. |
| later | Elasticsearch | After Oracle, if wanted |

## What is where

| Path | What it is |
| --- | --- |
| `docker-compose.yml` | Starts everything |
| `secrets/local.env` | Made-up passwords for the sample databases only. Never shared, never copied into an image (`.dockerignore`). |
| `sample_db/sqlserver/` | Scripts that build the made-up sample database and its logins. Run by `sample-sqlserver-setup` on every start, so the sample is always fresh. |
| `app/` | Safe Query's code and tests, one image (`safe-query:dev`) |
| `test_reports/` | Saved test results |

## Milestone 1: done

- SQL Server 2025 Developer edition (`2025-CU9-GDR1-ubuntu-24.04`), not reachable from outside Docker.
- Database `TradesDB` with made-up `DESKS` (4), `CLIENTS` (60, made-up names, emails `@example.com`, phones) and `TRADES` (20,000, 2024 and 2025, about 6% cancelled).
- Login `sq_reader`: only `db_datareader`. Tests prove it can read, and that delete, update, insert, drop, create, truncate, alter, select-into and create procedure are all refused by the database itself.
- 12 tests pass.


## Milestone 2: done

- **Connector** `app/safe_query/connectors/sqlserver.py`: a clean connection for every query, time limit, stops reading after the row limit, background run with a real stop (the worker cancels its own query; no KILL), the database's own cost estimate, and a check that the login can do no more than its role (it refuses an admin login).
- **Guardrails** `app/safe_query/guardrails/sql_guard.py`: all 10 read checks of architecture section 16 with SQLGlot. Check 8 (masking) is already in, using the first labels in `app/config/labels_seed.yaml`; milestone 3 moves labels into Safe Query's own database.
- **What runs is what was checked:** the SQL sent to the database is generated from the checked tree.
- **Traces** with OpenTelemetry to Aspire Dashboard at http://127.0.0.1:18888, one span per step with the tracking number. Text values in recorded queries are hidden.
- **Type a query by hand:** `docker compose exec safe-query python -m safe_query.cli "SELECT ..."`
- **Back door decision:** use each database's own driver. Evidence in `evaluations/m2_back_door/RESULT.md`.
- 58 tests pass (milestones 1 and 2).

## Milestone 3: done

- **Safe Query's own database** (`safe-query-db`, PostgreSQL 18): every table of architecture section 27 for part 1, in `app/safe_query/store/schema/001_part1.sql`. Set up by `safe-query-db-setup`, which also seeds access rights and labels from `app/config/`.
- **Two locks on the records:** Safe Query's login `sq_app` may only add to audit_log, step_events, stop_events, feedback, settings and label history; a trigger refuses any change or delete even from the database admin.
- **Audit copy that can't be changed:** every audit record is also written once to Azurite (`audit-copy` container); writing the same blob again is refused.
- **Nothing runs without a record:** if the audit log can't be written, the request doesn't run (`AUDIT_UNAVAILABLE`).
- **Masking** in the query (step 3) and the **final PII check** (step 6, Presidio with spaCy `en_core_web_lg`). Database errors reach the Query writer with quoted values and anything private hidden.
- **Labels** in `column_labels`; a new column whose name looks private is private from the start, anything else unknown is "not sure".
- **Limits:** defaults and ceilings in `app/config/ceilings.yaml`; the manager's values in `settings` (newest row wins); nothing above a ceiling. `TOO_BIG` returns how many rows it would have been and a masked 5-row preview.
- 101 tests pass (milestones 1 to 3).

## Milestone 4: done

- **Templates** in `app/safe_query/templates/`: list objects (in pages), describe a table (with each column's label and the row count), get a definition (views, procedures, functions; tables as built DDL), relationships, and the column profile. The SQL for SQL Server is in `templates/sqlserver.yaml`, written once and tested.
- Templates run through sign-in (role), the guardrails (on the database's catalog views), the limits, the records and the stop check. They skip steps 2 and 4.
- Templates only show objects inside the agent's role. `dbo.*` in a role means every object in schema dbo (the knowledge base agent has this).
- **Column profile:** fixed rules see the values; only counts, lengths and patterns ("all look like emails") come back for private and "not sure" columns. Safe columns with 20 values or fewer also show their values, after the final PII check.
- **Definition scan** (`app/safe_query/secret_scan.py`): passwords, keys, and names, emails and phones in text values and comments are hidden, and the answer says what was hidden. If the scan fails, no definition is returned.
- The sample database now has a view, a function and two procedures, one with a made-up password, key and client names in its code. The read-only login got VIEW DEFINITION, and nothing more.
- **Stop check** (`app/safe_query/stops.py`) runs before every step. The stop buttons come in milestone 9.
- 118 tests pass (milestones 1 to 4).

## Milestone 5: done

- **Stand-in sign-in** (container `sign-in`, Keycloak 26.8.3, at http://localhost:8180). It stands in for Microsoft Entra ID. It holds made-up people (Mia Manager, Tom Techlead, two approvers, a developer, a data owner, a viewer, all with the same made-up password) and made-up agents, each with its own made-up secret. Its settings are in `sign_in/realm-safe-query.json`, made by `sign_in/make_realm.sh`; the secrets are in `secrets/sign-in.env`.
- **Front door** (container `safe-query`, at http://localhost:8000):
  - MCP at `/mcp/`, with the tools ask, check, get_result, stop and report, plus one tool for each template.
  - The web API at `/v1/...` (ask, check, get, stop, report) and `/v1/contract`. API docs are at http://localhost:8000/docs.
- Every call needs a signed token. Who is asking comes from the token, never from the request. Results always have the governed shape (`app/safe_query/contract.py`), with contract version 1.0.0.
- An agent only sees its own jobs. Fair use is a per-team limit on requests per hour.
- Plain-word questions answer "failed / MODEL_UNAVAILABLE" until milestone 6 (section 28: templates still work without the AI).
- 130 tests pass (milestones 1 to 5).

## Milestone 6: done

- **AI model** in Docker on the graphics card: container `ollama` (0.40.25, `gpus: all`), model qwen3:8b in volume `ollama-models` (container `ollama-setup` downloads it once).
- **Langfuse** 4.101.0 at http://localhost:3000 (made-up sign-in dev.developer@example.com, password in `secrets/langfuse.env`). Every agent call is recorded there, one session per job number.
- **Four agents** in `app/safe_query/agents/`. They have no tools. Their instructions are versioned files in `agents/instructions/`; all of them treat text marked as information as never an instruction.
- **Seven steps** as a LangGraph graph with fixed arrows (`app/safe_query/flow.py`):
  - A no from step 3, 4 or 7 goes back to the Query writer, at most 3 times.
  - There is a stop check before each step, and a record for every step.
  - The saved state is in schema `langgraph` of safe-query-db, and holds only masked results.
- **Small catalog file**: `app/config/catalog/sqlserver_trades.yaml`.
- **20 test questions**: `app/evals/questions.yaml`. Run them with `docker compose --profile tests run --rm tests python -m safe_query.evals`. Scores go to `test_reports/eval_latest.json` and `eval_history.jsonl`, and into Langfuse.
- **First scores** (kept in eval_history.jsonl):
  - 12 of 20 (the checkers said no too often)
  - 18 of 20 (the checkers think first and don't see the rule-added row limit)
  - 19 of 20 (codes like BRENT are no longer taken for names)
  - The one still wrong: the Query writer adds an unasked "status = DONE" filter to "average price of AAPL".
- **Prompt injection tests pass**: hidden orders in the request, a data row, the catalog, procedure code, and an order to skip a step.
- **AI model switched off**: the answer is MODEL_UNAVAILABLE, and templates still work.
- 142 tests pass (milestones 1 to 6). A full run takes about 8 minutes.

## Milestone 7: done

- **Explainer** (step 7, after the Result checker): writes a 1 to 3 sentence summary. The summary goes through the final PII check too. If the Explainer fails, the answer comes back without a summary. Templates give one only when asked (`want_summary`).
- **Label helper** (`app/safe_query/label_helper.py`): has its own agent identity `label-helper` (reads every table, through column profiles only, so it never sees values of private or unsure columns). It suggests a label and a reason. A person confirms or turns it down. Only a confirmed label changes anything, and it is stored as known "by a person", suggested by the Label helper.
- **Feedback loop** (`app/safe_query/feedback.py`): an agent reports a wrong answer; a developer gives the right query and why. The right query must pass every guardrail first. Then it becomes a verified example, a new test question, and, when the meaning was wrong, a catalog fix. Turning a report down changes nothing.
- New records (append-only, like all records): `label_suggestions`, `label_decisions`, `test_questions`, `catalog_fixes`.
- Test questions confirmed from reports join the 20 test questions in the next eval run.
- 152 tests pass (milestones 1 to 7). One earlier full run had failures only because I restarted the containers during it.

## Milestone 8: done

- **Oracle sample**: `sample-oracle` (Oracle Database Free 23.26, lite image) with the same made-up data, objects and secrets-in-code as SQL Server (`sample_db/oracle/`). Read-only login `sq_reader`: CREATE SESSION, SELECT on the tables and view, DEBUG on code (to read it, not run it).
- **What was added**, as the milestone says, and nothing else in the design changed:
  - a connector: `app/safe_query/connectors/oracle.py` (python-oracledb, thin mode, no Oracle client)
  - templates: `app/safe_query/templates/oracle.yaml`
  - allowed functions: a few harmless Oracle ones (TRUNC, NVL2, DECODE...), plus reading dates (`TO_DATE`, `DATE '...'`)
  - source facts for the Query writer (`writer_hints` in sources.yaml), a catalog file, labels and access rows
- The template rules now read each kind's habits from its template file (how text is joined, names in capitals, code by lines, sampling). SQL Server's file is unchanged.
- 35 Oracle tests (`app/tests/test_m8_oracle.py`): the same safety, masking, PII, size, time limit, stop, template and agent checks as for SQL Server.
- 186 of 187 tests passed in the full run; the one miss was the Query writer answering "What is the price?" instead of asking back. Its instructions now say so plainly (version 4).

## Milestone 9: done

- **Every request is a background job** (`app/safe_query/monitor.py`, `service.py`). The asker waits at most 30 seconds, then gets status `running` and the job number, and uses check and get.
- **The stop is real**: while a query runs, its worker looks every second for a stop record (Stop this request, Stop everything) and for the time limit, and stops the query in the database. A stop pressed in another program (the dashboard) works the same way.
- **The Query Monitor** looks at every running job every 2 minutes: after 1 hour it sends **one** mail to the person responsible for the asking agent (query with text values hidden, why, time so far, Continue and Stop links). After 4 hours it stops the query unless someone pressed Continue (each Continue gives 4 more hours, at most 3 times).
- **Pretend mailbox**: `test-mail` (Mailpit 1.35.1). Read the mails at http://localhost:8025.
- **People's buttons** (`app/safe_query/controls.py`): Stop this request, Continue, Stop everything, Resume. Each needs a short reason and is saved with who, when and why.
- **The Ops helper** (agent 7, `app/safe_query/ops_helper.py`): explains a failed or stopped request from its records (private values hidden). It runs by itself after a failure or stop, and on demand from the dashboard.
- **After a restart**: a job whose worker went quiet is picked up once. A question goes on from its last saved step (LangGraph), a template runs again (it only reads). A second restart ends it with `LEFT_BEHIND`.
- 10 tests (`app/tests/test_m9_monitor.py`).

## Milestone 10: done

- **Control dashboard** at http://localhost:8090 (container `safe-query-dashboard`, same image). Sign in as a made-up person, for example `mia.manager` (manager) or `vic.viewer` (viewer); the password is `PERSON_PASSWORD` in `secrets/sign-in.env`.
- **Web tools chosen** (build notes left this to milestone 10): FastAPI with Jinja2 pages and a little plain JavaScript that asks for updates every few seconds; Authlib for the company sign-in (OpenID Connect with PKCE). No separate front-end build.
- **What it shows**: the requests list, today's numbers, each team's use, the latest test score, the long queries, reported wrong answers; per request the seven steps live (with "sent back to step 2: try 2 of 3"), plain-words step details written by the Explainer on demand, and technical details folded away (query with text values hidden, checks, timings, the Ops helper's explanation).
- **Never real data values**: only the shape of an answer (rows, columns, hidden columns), never rows.
- **Buttons**: Stop this request, Continue (also from the mail links), "This is wrong", Stop everything and Resume, confirm or turn down a reported wrong answer, decide on the Label helper's suggestions, change limits on the settings page (never above a ceiling). Each asks "are you sure?" and for a short reason, and is recorded.
- The read and change switches on the settings page became real switches in milestone 11.
- 10 tests (`app/tests/test_m10_dashboard.py`) sign in through the real login page.

## Milestone 11: done

- **Switches** (`app/safe_query/switches.py`), per agent and source: Can read data, Can read definitions, Can add rows, Can change rows, Can delete rows, Can change tables, Ask for approval, Take a backup, plus Approvals needed (2), Approvers (a list), Keep backups (30 days), Time to approve (24 hours, ceiling 168).
- **A switch can never give more power than the login**: before a change switch goes on, Safe Query asks the database what its change login may do, and checks that it can do no more than its level. Where there is no such login, or it lacks the right, the switch stays greyed out with the reason. On the sample, Can change tables is greyed out everywhere (no "change structure" login), and Oracle's change switches too (no change login).
- **The change size limit (1,000 rows) is not a switch**: it is a ceiling in `config/ceilings.yaml`.
- Only managers change switches; every change is a new record with who, when and why, plus an audit record.
- **The read switches are real**: Can read data off refuses questions and column profiles (the table list still works: structure is not data); Can read definitions off refuses get_definition.
- Part 2 sample: the made-up table `dbo.DESK_TARGETS` and the change login `sq_changer`, which may add, change and delete rows of that table only (`sample_db/sqlserver/04_part2.sql`). The made-up agent `change-test-agent` uses it.
- 6 tests (`app/tests/test_m11_switches.py`).

## Milestone 12: done

- **The change guardrails** (`app/safe_query/guardrails/change_guard.py`): exactly one INSERT, UPDATE or DELETE, on one table inside the role, of a kind that is switched on; no joins, FROM part, TOP or OUTPUT; columns must exist; an insert names its columns and gives plain values; check 11: an update or delete must say which rows (a WHERE condition). Its conditions and values also pass the read checks.
- **The flow** (`app/safe_query/flow.py`, `changes.py`): steps 1 to 4 as for a read, then **preview** (row count and masked example rows; the Explainer describes it), **approvals**, **change**.
- **The change runs all in one piece** (`connectors/base.py`, `start_change`) on the change login: the rows are read and locked, copied to the backup, changed and counted. A different count, a failure or a stop: everything is undone.
- People see a change with text values hidden, except values of safe columns.
- **Undo** from the dashboard puts the rows back from the backup, in one piece, and checks the count.
- The agents learned about changes: Query writer v5 (`may_change`), Query checker v4, Explainer v4 (part C: a change for approvers).
- 23 tests (`app/tests/test_m12_changes.py`), one where the real Query writer writes the change itself.

## Milestone 13: done

- **The request pauses** in the LangGraph flow (`interrupt`) with status `waiting_for_approval`, saved in PostgreSQL. A fixed rule in the Safe Query service looks every 5 seconds and resumes it once the decision is in (approved, rejected, expired or stopped).
- **Mails hold only a link** to the request on the dashboard. **My approvals** inbox with tabs: waiting for me, I approved, I rejected, all requests (managers see everyone's). The overview shows changes waiting, and on whom.
- **Refused**: self-approval (the person responsible for the asking agent), any agent, anyone not on the list or not in the sign-in group of the same name, the same person twice, and an approval for another version of the change. One reject (with a reason) stops it. Not enough approvals in time: `expired`. Bigger than the size limit: at least one approval, whatever the switches say.
- **The approvers lists** (`app/config/approver_lists.yaml`): a stand-in for the company's mail lists and groups. Made-up approvers: ana.approver (responsible for change-test-agent), ali.approver, abe.approver.
- **Restart check, done by hand on Dec 21, 2026**: a change was paused, the Safe Query service was restarted, then two people approved; the change ran (1 row, backup b-0012). The tests also prove it every time: the test program pauses the request and the service, another program, resumes it.
- 9 tests (`app/tests/test_m13_approvals.py`), including the inbox and buttons through the real sign-in.

## Milestone 14: done

- **Safe Query's own backup space** (`app/safe_query/backups.py`): its own blob container `sq-backups` in the local Azurite, with its own setting in `secrets/backup-space.env`, which only the Safe Query service and the tests get, never the dashboard.
- Update or delete: the rows as they were. Insert: the keys of the rows that were added. The copy is taken inside the change, just before it runs; **no backup, no change**. Numbers b-0001, b-0002 and on.
- **Undo** puts deleted or changed rows back, or removes added rows, in one piece, and checks the count.
- **Expiry**: after Keep backups for (30 days). A week before, one mail per person lists the backups about to expire, with a Keep longer link (30 more days). Expired backups are deleted by the rules (once an hour), not through a request.
- Backups off for an agent: the switch asks "are you sure?", and every mail says "no backup, this can't be undone".
- The dashboard shows which backups exist, never what is inside.
- 7 tests (`app/tests/test_m14_backups.py`).

## Decisions

| Date | Decision | Why |
| --- | --- | --- |
| Dec 21, 2026 | The sample database is rebuilt from the scripts every time it starts | Tests always start from the same made-up data |
| Dec 21, 2026 | SQL Server is not published to a PC port | Only Safe Query's containers need it. Smaller attack surface. |
| Dec 21, 2026 | One image for Safe Query and its tests | The tests run exactly the code that ships |
| Dec 21, 2026 | Starting SQL Server sets `ACCEPT_EULA=Y` for the free Developer edition | Required by Microsoft's image. The build notes chose this edition for development only, and the owner gave permission to install it in Docker. |
| Dec 21, 2026 | The read-only check allows `CONNECT`, `SELECT` and `VIEW ...` rights only | SQL Server gives everyone two "view key definition" rights by default. They show metadata only. |
| Dec 21, 2026 | Secrets split in two files: `sqlserver-admin.env` (sample database and tests only) and `safe-query.env` (Safe Query's own logins) | Safe Query's container never gets the admin password |
| Dec 21, 2026 | The read-only login also gets SHOWPLAN | Guardrail 10 needs the database's own estimate. SHOWPLAN shows a plan without running anything and can't change data. |
| Dec 21, 2026 | Back door: each database's own Python driver, not Trino or MCP Toolbox | Only option meeting every need in build notes section 3. See `evaluations/m2_back_door/RESULT.md`. |
| Dec 21, 2026 | Guardrail 9 enforces the limit by rewriting the query to ask for one row more than the limit | The database stops early, and Safe Query knows whether there were more rows, which `TOO_BIG` needs (sections 10 and 32) |
| Dec 21, 2026 | Masking follows a column through subqueries, CTEs and unions to the output. A column used only inside COUNT is not masked. Anything it can't trace is masked. | "Hidden until known safe" (section 4), and private columns may still be counted (section 18) |
| Dec 21, 2026 | Guardrail 10 threshold: estimated cost 500 for the sample source (my call) | A full scan of TRADES costs under 1; a triple cross join costs far more |
| Dec 21, 2026 | Text values in queries are hidden in traces and records; dates are kept | Section 18: values in a request can be private |
| Dec 21, 2026 | Table hints, locking reads and NEXT VALUE FOR are refused | They lock rows or change state |
| Dec 21, 2026 | A masked aggregate becomes `MIN('***')`, not `'***'` | Keeps one row per group, so masking never changes how many rows come back |
| Dec 21, 2026 | Status changes of a wrong-answer report, and setting changes, are new rows | Section 27: these records can only be added to |
| Dec 21, 2026 | The catalog alone can't make a column safe; only Safe Query's confirmed label can. Private from either side wins. | Section 9 and "hidden until known safe" |
| Dec 21, 2026 | The final PII check replaces only the private part of a value with `***` | A notes column stays useful, while the phone number in it is hidden |
| Dec 21, 2026 | `TOO_BIG` is returned with status `refused` | Section 10: Safe Query doesn't return the answer, and says why with a code |
| Dec 21, 2026 | Azurite's public development key is used for the audit copy on the PC | It is Microsoft's published made-up key for the emulator, not a real credential. At work: a cloud identity. |
| Dec 21, 2026 | Templates show only objects inside the agent's role; relationships only when both ends are inside | Section 13: an agent never gets tables outside its role |
| Dec 21, 2026 | A safe column shows its values in the profile when it has 20 distinct values or fewer (my call) | Section 14: few-value safe columns are the most useful for understanding meaning |
| Dec 21, 2026 | The profile works on a sample of 100,000 rows above 1,000,000 rows, and says so (proposed in section 14) | Protects big tables |
| Dec 21, 2026 | Seeds only add missing agents and labels, never overwrite | The manager's later changes are kept |
| Dec 21, 2026 | The private value check reads text with quotes replaced by spaces | The name model missed names written in quotes |
| Dec 21, 2026 | Stand-in sign-in is Keycloak; agents sign in with their own client secret (client credentials), and people sign in through the browser | Build notes: a stand-in for Entra ID; at work only the issuer and key address change |
| Dec 21, 2026 | MCP runs stateless with JSON replies, mounted at /mcp/ in the same program as the web API | One program, one set of checks; no session state to lose |
| Dec 21, 2026 | Results are kept 24 hours for "get", then expire (my call) | Section 27: results are not kept long |
| Dec 21, 2026 | Fair use: 2000 requests per hour per team by default (my call) | Section 25: one busy team can't slow everyone else down |
| Dec 21, 2026 | AI model qwen3:8b on Ollama in Docker with the graphics card; thinking off for the Context finder and Query writer, on for the two checkers (my call) | Fast on an 8 GB card; the judges were unreliable without thinking (yes rate 34% on right queries) |
| Dec 21, 2026 | The checkers see the checked query without the row limit the rules added (an ORDER BY with TOP stays) | They kept saying no to the rules' own limit; the limit is enforced by fixed rules anyway |
| Dec 21, 2026 | The checkers are told which columns the rules hid | Hidden values are required, never a mistake |
| Dec 21, 2026 | Final PII check: a single all-capital code (2 to 12 letters/digits, like BRENT) is never taken for a person's name; emails, phones and the rest still are | The name model hid the oil code BRENT |
| Dec 21, 2026 | Langfuse has its own PostgreSQL, ClickHouse, MinIO and Redis | Kept apart from Safe Query's records; at work it is the big project's shared Langfuse |
| Dec 21, 2026 | The context package holds only the chosen tables inside the role; with no catalog it says "less sure" | Section 13: small context |
| Dec 21, 2026 | Evals score a result as right when its values match the reference result (column names, order and extra helpful columns don't matter) | The same answer can be written many ways |
| Dec 21, 2026 | Azure OpenAI is not set up: it needs a real account (AI_PROVIDER setting is ready) | Company service, can't be done locally |
| Dec 21, 2026 | The Label helper is its own agent identity (`label-helper`) with read access to every sample table | Section 19: suggestions come from an agent, through column profiles, never values |
| Dec 21, 2026 | A developer's "right query" from a report must pass every guardrail before it is saved | A verified example must never teach an unsafe query |
| Dec 21, 2026 | Catalog fixes are stored as records and laid over the catalog file | Records can only be added to; the file stays as written |
| Dec 21, 2026 | Oracle uses the "lite" Free image and its own tablespace for the sample | Smallest image; the lite image has no USERS tablespace |
| Dec 21, 2026 | Oracle's read-only login gets DEBUG on code, not EXECUTE | DEBUG shows the code in ALL_SOURCE but can't run it |
| Dec 21, 2026 | Oracle catalog templates skip the database's estimate (check 10 passes on fixed limits: page size and time limit) | Oracle gives a read-only login no plan for its catalog views (ORA-01039). The template queries are fixed and reviewed. Queries on data still get the estimate. |
| Dec 21, 2026 | Oracle cost ceiling 5000 (my call) | Oracle counts cost differently from SQL Server |
| Dec 21, 2026 | Seeds also add a new source for an agent that was seeded before (never removing or overwriting) | Adding Oracle must reach the existing agents; the manager's changes stay |
| Dec 21, 2026 | Each source gets short "source facts" for the Query writer (how to limit rows, dates, names) | Section 13: the context package says which database it is; the writer must write that database's language |
| Dec 21, 2026 | Every request runs as a background job; the worker checks for a stop every second while a query runs | Section 20: a job number after 30 seconds; section 22: the stop is real, even when pressed in another program |
| Dec 21, 2026 | The Query Monitor owns the 4-hour time limit; the database driver only has a backstop (4 periods plus a minute) | Continue must be able to give more time |
| Dec 21, 2026 | Continue gives one more period, at most 3 times per query (my call) | A query can't be kept running for ever |
| Dec 21, 2026 | Stop this request and Continue: everyone signed in except viewers. Stop everything and Resume: managers and tech leads (my call) | Section 34 leaves this to decide while building |
| Dec 21, 2026 | A job left behind by a restart is picked up once; a question goes on from its saved step, a template runs again | Section 28: Safe Query picks up running jobs; a read is safe to run again |
| Dec 21, 2026 | The Ops helper explains every failed or stopped request by itself, except when the AI model is down (then on demand) | Section 20; without the model it can't run anyway |
| Dec 21, 2026 | Queries are recorded in the job list with text values hidden | Section 18 |
| Dec 21, 2026 | Dashboard: FastAPI + Jinja2 pages + a little plain JavaScript; Authlib for sign-in | Fewest parts; same language and image as Safe Query; Authlib is a mature sign-in library |
| Dec 21, 2026 | Confirming a reported wrong answer: developers, data owners and tech leads. Label decisions: data owners and tech leads. Limits: managers (my call) | Section 19 names developers and data owners; section 34 leaves the rest open |
| Dec 21, 2026 | The dashboard shows the shape of an answer, never its rows, not even masked ones | Section 22: the dashboard never shows real data values |
| Dec 21, 2026 | The dashboard's client secret moved to its own file, read by the sign-in and the dashboard | The dashboard never gets the agents' secrets |
| Dec 21, 2026 | Part 2 sample: a separate made-up table (DESK_TARGETS) and a change login allowed on that table only | Changes never touch the trades, so the part 1 tests keep their numbers; the login is the first lock |
| Dec 21, 2026 | A change switch asks the database's own rights every time (kept a minute), not only when it is switched on | A switch can never give more power than the login, even if the login changes later |
| Dec 21, 2026 | Can read data off still allows the table list and table descriptions | Structure is not data; Can read definitions covers code |
| Dec 21, 2026 | A change can't use joins, a FROM part, TOP or OUTPUT, and an insert gives plain values or one SELECT | The preview count and the backup must cover exactly the rows the change touches |
| Dec 21, 2026 | In a shown change, text values are hidden unless they belong to a safe column; numbers are kept | Section 34 asks how values in a change are hidden: approvers must see which rows, without private values |
| Dec 21, 2026 | The approval page shows masked example rows (the only place the dashboard shows rows) | Section 21: approvers see example rows before they say yes; they are masked like any read |
| Dec 21, 2026 | Approvers are the people on a list in `config/approver_lists.yaml` who are also in the sign-in group of the same name | A stand-in for the company's mail lists and groups (open question, section 34) |
| Dec 21, 2026 | The person responsible for the asking agent counts as the asker: they can't approve | Section 21: nobody approves their own request |
| Dec 21, 2026 | A fixed rule looks for decided changes every 5 seconds, and claims each one before resuming it | Survives a restart; two workers never run the same change |
| Dec 21, 2026 | Before running, a change is checked again and is never run twice (a "changed" record stops it) | After a restart the flow may run its last step again |
| Dec 21, 2026 | The backup needs a primary key on the table | Undo must know exactly which rows to put back |
| Dec 21, 2026 | Backup space on the PC: its own container in Azurite, its own setting, only for the Safe Query service | Build notes: Azurite for part 2 backups. Where it lives at work is an open question for the company (build notes, open questions). |
| Dec 21, 2026 | Keep longer adds 30 days; backup housekeeping runs once an hour | The daily rule is checked often enough; one reminder per backup |
| Dec 21, 2026 | Keep longer and Undo: managers, tech leads and approvers (my call) | Section 21 says "anyone allowed"; section 34 leaves who open |
| Dec 21, 2026 | A third made-up approver (abe.approver) | Two approvals are needed and the responsible person can't approve |
| Dec 21, 2026 | Every database login is now checked before its first use, at the one place all connections open; a login that can do more than its level gets `LOGIN_TOO_POWERFUL` and nothing runs. A proven login is checked again after an hour (my call). | Architecture section 26 says so. The check was built in milestone 2 but only ran for the part 2 switches. Found while writing the company setup guide. |
| Dec 21, 2026 | A clean copy for the company in `E:\gemini_project_building\safe_query_for_company`, with `COMPANY_SETUP.md` (and Word/PDF copies) | Shared with the company's DevOps and database teams. Leaves out local passwords, test logs, this diary and the knowledge base files. Refresh it after changes here. |
| Dec 21, 2026 | Only the service runs changes and undos. The dashboard just records the decision, and the service picks it up within 5 seconds. | Found while taking pictures for the slides: approving or undoing on the real dashboard failed with `BACKUP_FAILED`, because the dashboard tried to run the change itself and has no backup access, on purpose. The tests missed it because they approved from the test container. A new test now presses the buttons on the real dashboard. |
| Dec 21, 2026 | The backup page shows the reason for each event | After an undo or "keep longer" the page gave an error, because the reason was never read from the database. The same test now opens the page after an undo. |
| Dec 21, 2026 | Slides for the team and manager: `docs/Safe_Query_Presentation.pdf`, made from `tools/slides/` | Explains the design, why each dashboard page exists, and how other teams can use it. It needs the Segoe UI fonts in `tools/slides/fonts/` (copy them from Windows) and prints with `make.py` in the Playwright container, with the folder mounted at `/deck`. |
| Dec 23, 2026 | When no table fits a request, Safe Query asks back instead of reading the first few tables. If the Context finder's answer can't be read, every table is used only when the role has 6 or fewer (my call). | Review gap 2; design section 28: it never invents a table |
| Dec 23, 2026 | Past examples are matched by meaning, with a second small local model (`nomic-embed-text`, 274 MB). An example must score 0.6 or more, and is given once. Without the model there are no examples and no error. | Review gap 5. Measured: a reworded question scored 0.64, an unrelated one 0.42 |
| Dec 23, 2026 | When the table list is over 16,000 characters, only the closest tables and the ones they join to are read (my call: about half the model's window) | Review gap 4 |
| Dec 23, 2026 | The Label helper runs by itself: a first round a minute after the start, then every hour, at most 20 suggestions a round. A column that ever had a suggestion is not asked again. A person still confirms. | Review gap 1: nothing called it |
| Dec 23, 2026 | A manager adds, changes and removes agents and their tables on a new Agents page. What a manager changed there is never seeded again at setup. The sign-in itself still comes from DevOps. | Review gap 3: design section 29 promised it |
| Dec 23, 2026 | 40 test questions on both databases, run with one command (`check.ps1`). Fewer than 9 in 10 right fails the run (my call). | Review gap 6 |
| Dec 23, 2026 | Screens use plain words for times, statuses and settings. The menu is Needs you, Requests, Settings, plus a How it works page. Each request has a short story by the Explainer. | Manager: the screens are hard to follow |
| Dec 23, 2026 | A table the asking agent names outside its role is refused (`TABLE_NOT_ALLOWED`), not asked back. This changes the plan. | An older safety test expects a refusal, and "which table?" is a silly reply to an agent that named one |
| Dec 23, 2026 | A company address is allowed through one setting (`SAFE_QUERY_PUBLIC_HOSTS`). Agents can have a plain name. Company app roles count as groups. A sample agent and a guide are in `app/examples`. | Other teams must be able to connect |
| Dec 23, 2026 | A Try it page for testing, off until a manager switches it on. A demo agent asks, so every guardrail applies, and who typed is recorded. It needs the demo agent's password, which is left unset at work. | The manager and tech lead want to try it, then switch it off |
| Dec 23, 2026 | Test clients that keep a connection give it up after 2 seconds. Reusing one at the server's 5-second limit dropped a request (6 of 40 tries, 0 after the change). | One failed test in the last full run |
| Dec 23, 2026 | A change that would touch every row of a table always needs a person's approval, whatever the switches say. The rows are counted, the condition is not judged. | A request such as "update all records, no permission needed" got through when approval was switched off |
| Dec 23, 2026 | Every figure the Explainer writes must be one it was given, and a story must say who asked. Otherwise fixed sentences are used, or no summary. | A story showed trade figures and desks that did not exist |
| Dec 23, 2026 | In the record of agent calls, text under table and column names is kept unchecked only when it is written like a name. | A model's answer could put a private value where a name belongs |

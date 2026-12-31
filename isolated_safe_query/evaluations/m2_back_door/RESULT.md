# Milestone 2: which back door? Result

Tried on Dec 21, 2026, in Docker, against the made-up sample SQL Server. The raw results are in `test_reports/m2_back_door_evaluation.json`. Run it again with `docker compose up -d` in this folder, then `evaluate.py` in the safe-query image.

| Need (build notes section 3) | Database driver (pyodbc + Microsoft ODBC 18) | Trino 484 | MCP Toolbox 1.21.0 |
| --- | --- | --- | --- |
| Row limit and time limit on every query | Yes (tested) | Partly: we would still add our own | No: `execute_sql` takes only `sql` |
| Only small results come back | Yes: it stops reading after the limit (tested) | Yes, in pages | No: 20,000 rows came back in one block |
| Background query and stop | Yes: the worker cancels its own query (tested) | Yes: cancel through its web API | No: the call blocks, with no job number and no stop |
| One command per request | Our guardrails | Our guardrails | No: two commands were accepted and run |
| Definitions and procedure code | Yes: the database's own views | No procedure code | Yes |
| No stored password | Yes: password fetched only when connecting, kept in memory; cloud identity at work | No: password in the catalog file | No: password in its config |
| Our audit log and the database's audit match | Yes: the database receives exactly the query we checked | No: the database receives SQL that Trino wrote | Not checked |
| Raw pass-through to block | None | `system.query` runs raw SQL and must be blocked | `execute_sql` is raw SQL |
| More to run | Nothing | A Java engine with its own containers and settings | One more server |

**Decision: use each database's own driver.** It is the only option that meets every need, and it adds nothing to run. Trino stays the fallback if a future source has no good Python driver. MCP Toolbox is a tool for developers with a person watching, as its own documentation says, not a back door for production agents.

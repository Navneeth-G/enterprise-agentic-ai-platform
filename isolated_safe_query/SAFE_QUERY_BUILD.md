# Safe Query: Build Notes

Last updated: Dec 21, 2026

This document says **which tools** we use, **where** Safe Query runs, **who builds it**, and **in what order**. The design itself, what must happen and why, is in `SAFE_QUERY_ARCHITECTURE.md`. Tools can change here without changing the design.

Everything here is proposed unless it says otherwise, and can be changed after testing.

## Contents

1. [How we work](#1-how-we-work)
2. [Who builds it: agents, not hand-written code](#2-who-builds-it-agents-not-hand-written-code)
3. [MCP in front, drivers behind](#3-mcp-in-front-drivers-behind)
4. [The tools](#4-the-tools)
5. [Looked at, not chosen](#5-looked-at-not-chosen)
6. [From the PC to the company cloud](#6-from-the-pc-to-the-company-cloud)
7. [Living next to the big agentic project](#7-living-next-to-the-big-agentic-project)
8. [How results come back from each source](#8-how-results-come-back-from-each-source)
9. [Audit and proof: which tools](#9-audit-and-proof-which-tools)
10. [Build plan](#10-build-plan)
11. [The demo in Docker](#11-the-demo-in-docker)
12. [Open questions about tools and the cloud](#12-open-questions-about-tools-and-the-cloud)
13. [Sources](#13-sources)

## 1. How we work

Agreed:
- **Everything runs in Docker.** Nothing more is installed on the PC itself, so nothing on the PC can break. Docker and Ollama are already installed.
- **The same containers move to the company cloud.** The company provides Azure Container Apps to run them and Azure Blob Storage for files.
- **Reuse first.** If a mature open source tool or an Azure service already does a job, we use it, and we build only what is left.
- **Production grade from the start.** That comes mostly from how we build: tests after every change, least-privilege logins, no stored passwords, health checks, clear logs and fixed tool versions.
- **No stored credentials.** Sign-in uses the company's single sign-on, and database access uses a cloud identity or the company's secret store. DevOps runs both. See architecture section 23.
- **Nobody writes code by hand.** A coding agent builds everything, and engineers review and approve (section 2).
- **Two parts.** Safe reading first, then safe changes (architecture section 7).

Python is installed on this PC, but we don't use it. All code runs inside containers.

Docker was cleaned completely on Dec 21, 2026, so every image downloads fresh.

## 2. Who builds it: agents, not hand-written code

| Job | Who |
| --- | --- |
| Writing and changing Safe Query's code, tests, templates, connectors and agent instructions | A coding agent: Claude Code now, or whichever coding agent the company allows |
| Running every test after every change | Automatically, in the container, and in the company's release pipeline |
| Reviewing and approving each change | An engineer: reads it, doesn't write it |
| Building and releasing the new version to Azure Container Apps | The company's release pipeline, run by DevOps |
| Everything while Safe Query runs | Its own agents and fixed rules (architecture sections 5 and 29) |

How a change happens, on the PC now and at work later:

```text
1. the coding agent makes the change
2. all tests run           (a test fails: the coding agent fixes it, back to 2)
3. an engineer approves    (reads it, doesn't write it)
4. release to Azure Container Apps
```

This is harness engineering: engineers design the rules and the tests, and coding agents do the work inside them.

## 3. MCP in front, drivers behind

```text
other agents  --MCP or API-->  SAFE QUERY  --driver-->  SQL Server
               (front door)                (back door)   Oracle
                                                         Snowflake
                                                         Elasticsearch
```

- **The front door is MCP**, the standard way for AI agents to use tools, plus a plain web API for programs that don't speak MCP. This is how agents talk to Safe Query.
- **The back door uses each database's own Python driver.** Inside Safe Query, it is a fixed rule talking to the database, not an AI. The drivers give us everything we need: fetching in batches, background queries, stopping a query, and sign-in with a cloud identity where the database allows it.

**Why not MCP servers behind Safe Query.** MCP servers are made so that an AI agent can call a tool and get one block of results back. We checked Google's MCP Toolbox for Databases on Dec 21, 2026:
- Its "run SQL" tool takes only the query. It has no row limit and no time limit setting, so it would never protect us on its own.
- Its SQL Server settings require a username and password written in its config. That breaks the rule of no stored credentials, and we found no way to sign in with an Azure identity.
- The pages we read don't mention fetching in batches, background queries or stopping a query.

Separate MCP servers from each database company would have the same main problem, and would add four different servers to maintain.

**Trino is the other option.** It is one open source query engine with connectors for all four sources, and it can stop queries, return results in pages, and hide columns or filter rows through policy rules. But it is a bigger system to run, it has a "pass the raw query straight through" feature that skips its rules and would have to be blocked, it doesn't show definitions or stored procedure code well, and the database's own audit would see only Trino's login.

**Milestone 2 decides on evidence.** We try the drivers, Trino, and MCP Toolbox where it is easy, before we depend on any of them. Whatever we pick, only the connectors change.

## 4. The tools

Checked on Dec 21, 2026.

| Job | Tool | Open source? | Notes |
| --- | --- | --- | --- |
| Run everything | Docker and Docker Compose | Yes | One file starts the whole project |
| Our code | Python, inside containers | Yes | SQLGlot, Presidio, LangGraph and the database drivers all work with it |
| The seven-step flow and the seven agents | [LangGraph](https://docs.langchain.com/oss/python/langgraph/human-in-the-loop) | Yes | Steps as a graph with fixed arrows, each request's state saved in PostgreSQL, and built-in pauses for approvals (part 2). It is a library inside our container, so it runs the same on the PC and in Azure. |
| AI model on the PC | [Ollama](https://ollama.com), in Docker or the copy already on the laptop | Yes | A local model, so nothing leaves the laptop while testing. Which model is decided in milestone 6. |
| AI model at work | Azure OpenAI, or whatever the company allows | No, a company service | Only a setting changes |
| AI agent records and test scores | [Langfuse](https://langfuse.com/self-hosting) | Yes, MIT core | From milestone 6. Shared with the big agentic project (section 7). Some enterprise features are paid, but we don't need them. |
| Talk to SQL Server | The SQL Server Python driver, such as pyodbc with Microsoft's ODBC driver, or Microsoft's newer mssql-python | Yes | To confirm in milestone 2 |
| Talk to Oracle | python-oracledb | Yes | From milestone 8. Supports `fetchmany` and cancelling a query. |
| Talk to Snowflake | snowflake-connector-python | Yes | Later. Supports background queries and cancelling by query ID. |
| Talk to Elasticsearch | The Elasticsearch Python client | Yes | Later. Pages through results. |
| Read and check queries | [SQLGlot](https://github.com/tobymao/sqlglot) | Yes, MIT | Reads many kinds of SQL, can show two commands sent together, can change a column inside a query, and can trace which source column an output came from |
| Find private values | [Microsoft Presidio](https://github.com/data-privacy-stack/presidio) | Yes, MIT | Used by the final PII check, the column profile and the definition scan. It can miss things, so people still confirm. |
| Safe Query's own database | PostgreSQL | Yes | Also holds LangGraph's saved state |
| Pretend mailbox | Mailpit | Yes | So no real mail is sent while testing |
| File storage on the PC | Azurite | Yes | Microsoft's official copy of Azure Blob Storage, for the audit copy and part 2 backups |
| Traces and logs | OpenTelemetry | Yes | The common standard. Works on the PC and in Azure. |
| Viewing traces on the PC | Aspire Dashboard (Microsoft) | Yes | For developers only. It forgets everything when it restarts. |
| The front door for agents | The MCP Python library | Yes | |
| The front door for programs | A small web API | Yes | Which web tools, decided in milestone 5 |
| Tests | pytest | Yes | |
| Control dashboard, approvals inbox and settings page | Our own small web app, built by the coding agent | Yes | No tool can draw our exact flow. Which web tools, decided in milestone 10. |
| Sign-in for people and agents | [Container Apps built-in sign-in](https://learn.microsoft.com/en-us/azure/container-apps/authentication-entra) with Microsoft Entra ID | No, a company service | No sign-in code of our own. Microsoft also recommends it for MCP servers on Container Apps. On the PC we need a stand-in with made-up users, decided in milestone 5. |
| Fair use limits in front of Safe Query (optional) | [Azure API Management](https://developer.microsoft.com/blog/claude-ready-secure-mcp-apim/) | No, a company service | Can sit in front of MCP servers, with Entra sign-in and rate limits. DevOps's call. |
| Passwords that can't be avoided | The company's secret store, most likely Azure Key Vault | No, a company service | On the PC, a local file with made-up passwords for the sample databases only |
| Backup space | To decide in part 2 | | For example a separate database, or Blob storage. It must be protected as well as the databases. |
| Sample SQL Server | [SQL Server Developer edition](https://learn.microsoft.com/en-us/sql/linux/quickstart-install-connect-docker) | **Free, but not open source** | For development only |
| Sample Oracle | [Oracle Database Free](https://container-registry.oracle.com/ords/ocr/ba/database/free) | **Free, but not open source** | From milestone 8 |
| The coding agent | Claude Code | No | Builds and changes everything (section 2) |
| Word and PDF copies of the documents | A small docs container in `tools/docs/` | Yes | See `tools/docs/README.md` |

Driver names and abilities above are from memory and are checked in the milestone that first uses each one.

**For the knowledge base project, not Safe Query:** [OpenMetadata](https://docs.open-metadata.org/v2.0.x/connectors/database/mssql.md), an open source data catalog, already reads tables, views, stored procedures, definitions, lineage and column profiles from SQL Server, Oracle and Snowflake, and labels private columns. It could do much of the knowledge base's structure work. It needs its own read login to each database and several containers, so it is decided together with the knowledge base design.

## 5. Looked at, not chosen

| Tool | Why not |
| --- | --- |
| [MCP Toolbox for Databases](https://github.com/googleapis/mcp-toolbox) (Google) | Open source (Apache-2.0) and active, and runs in Docker and Azure Container Apps. But no row or time limits, a password in its config, and no batches, background queries or stopping that we could find. Tested in milestone 2 anyway. |
| Separate MCP servers from each database company | Same main problem as above, plus four different servers to maintain |
| [Durable Task Scheduler](https://learn.microsoft.com/en-au/azure/durable-task/scheduler/develop-with-durable-task-scheduler) (Azure) | Good for long waits and approvals, with an official Docker emulator. LangGraph does the same job and also runs the agents, so one tool instead of two. |
| [Microsoft Agent Framework](https://devblogs.microsoft.com/agent-framework/microsoft-agent-framework-version-1-0/) | Open source and supports MCP. LangGraph covers the flow and the agents together. |
| [Dapr Workflow](https://dapr.io/workflow/) | Does long waits and approvals, but we couldn't confirm it works on Container Apps |
| Microsoft Purview | Azure's own data catalog. It can scan SQL Server, Oracle and Snowflake and label sensitive data, but it can't run on a PC. Worth asking whether the company has it, because its labels could feed ours. |
| [WrenAI](https://github.com/Canner/WrenAI) | A whole platform, much bigger than we need. We learn from it: it keeps business meanings in files that people review, like our data catalog. Its core is Apache-2.0, and it says it may add AGPL parts later. |
| [Vanna](https://github.com/vanna-ai/vanna) | Archived. Nobody works on it any more. |
| Dataherald | Its last change was in July 2024 |
| [DBHub](https://github.com/bytebase/dbhub) | Good and small, but doesn't list Snowflake or Elasticsearch |
| [Microsoft SQL MCP Server](https://learn.microsoft.com/azure/data-api-builder/mcp/overview) | Open source, but doesn't support Oracle or Snowflake |
| Small "safe database MCP servers" on GitHub, such as [dbeaver-mcp-rs](https://github.com/yjgoo/dbeaver-mcp-rs) and [governed-text2sql-mcp](https://github.com/shubham87in/governed-text2sql-mcp) | Personal projects. None covers our four sources plus approvals, and most hide columns by name only. Not production grade. |
| [IBM ContextForge](https://github.com/IBM/mcp-context-forge), [Lasso MCP Gateway](https://github.com/lasso-security/mcp-gateway) | Gateways in front of many tools. We don't need one. Lasso's last change was in January 2026. |
| [LibreChat](https://github.com/LibreChat-AI/LibreChat) | A good open source chat screen, but Safe Query has no chat screen. Its users are AI agents. |
| Open WebUI | Its licence isn't real open source, and has branding rules above 50 users |
| Chainlit | Archived in September 2026 |

## 6. From the PC to the company cloud

| Safe Query needs | On the PC (Docker) | At work (Azure) | Notes |
| --- | --- | --- | --- |
| Our code, with LangGraph and the agents inside | Our own containers | Azure Container Apps | The same containers. Only the settings change. |
| Its own database, and LangGraph's saved state | PostgreSQL container | Azure Database for PostgreSQL | To confirm at work |
| AI model | Ollama | Azure OpenAI, if the company allows it | |
| AI agent records and test scores | Langfuse containers | The big project's shared Langfuse | Langfuse needs PostgreSQL, Redis, ClickHouse and file storage. ClickHouse isn't an Azure service, so DevOps would run it. |
| Sample databases | SQL Server and Oracle containers | The company's real databases | |
| File storage | Azurite | Azure Blob Storage | Official Microsoft emulator |
| Traces and logs | Aspire Dashboard | Application Insights | Both take OpenTelemetry |
| People and agents signing in | A stand-in sign-in service with made-up users | Container Apps built-in sign-in with Entra ID | Run by IT and DevOps |
| Safe Query reaching databases | A made-up password in a local file, for the sample databases only | A cloud identity (managed identity), or a password fetched from Azure Key Vault | No official local copy of Key Vault exists, only community ones, so we don't use one |
| Mail | Mailpit | The company's mail service | To ask at work |
| Releasing a new version | The coding agent runs the tests in Docker | The company's release pipeline | To ask DevOps |

Many companies require every container to come from their own registry, usually Azure Container Registry. DevOps copies each container there once and scans it.

Microsoft also has official local copies of Service Bus, Event Hubs and Cosmos DB. Safe Query doesn't need any of them.

## 7. Living next to the big agentic project

Safe Query is one part of a bigger agentic project. Both can use LangGraph and Langfuse without clashing:

```text
BIG AGENTIC PROJECT           SAFE QUERY
(its own containers)          (its own containers)
  its own LangGraph  --MCP-->   its own LangGraph
                                its own database
          \                    /
           +--> ONE shared Langfuse, one project each
```

- **LangGraph:** each one is a library inside its own container. They share nothing, so each can even use a different version.
- **Langfuse:** one shared Langfuse for the whole big project, with a separate project inside it for Safe Query. That is one Langfuse to run in Azure instead of two, and a developer can follow a request from the big agent into Safe Query in one place.
- **The one rule:** the big project calls Safe Query only through its front door, and never pulls Safe Query's code into its own flow (architecture section 25).

## 8. How results come back from each source

Only Safe Query's connectors fetch rows. No AI agent ever calls a database or receives raw rows. From memory, to check in the milestone that first uses each source:

| Source | Fetching | Long answers | Background and stop |
| --- | --- | --- | --- |
| SQL Server | Fetch rows through the driver | Fetch in batches, such as 10,000 rows at a time, so memory stays small | A background worker keeps the connection open and cancels its own query. We avoid SQL Server's KILL command, because it needs extra rights. |
| Oracle | The same | The same | The worker cancels its own query |
| Snowflake | Fetch rows through the driver | Fetch in batches | Built in: a query ID, the result can be collected later from a new connection, results are kept for 24 hours, and a query can be cancelled by its ID |
| Elasticsearch | Search returns matches | Page through the results | To check |

The final PII check also runs batch by batch.

Sources: [Snowflake background queries](https://docs.snowflake.com/en/developer-guide/python-connector/python-connector-example), [Snowflake saved results](https://docs.snowflake.com/en/user-guide/querying-persisted-results), [SQL Server KILL](https://learn.microsoft.com/en-us/sql/t-sql/language-elements/kill-transact-sql), [Oracle cancel](https://python-oracledb.readthedocs.io/en/latest/api_manual/connection.html).

## 9. Audit and proof: which tools

| Record (architecture section 24) | On the PC | At work |
| --- | --- | --- |
| Audit log | A table in PostgreSQL that Safe Query's login can add to but not change | The same, in Azure Database for PostgreSQL |
| Copy that can't be changed | A folder in Azurite | Azure Blob Storage with its "write once" setting. To check when we get there. |
| Traces | OpenTelemetry, viewed in Aspire Dashboard | OpenTelemetry, viewed in Application Insights |
| AI agent records and test scores | Langfuse | The shared Langfuse |
| The database's own audit | SQL Server's and Oracle's built-in audit, switched on in the sample databases | Switched on by the company's database team |
| Test reports | Saved after every test run | The same |
| Changes to Safe Query itself | The coding agent's changes and test results, kept in the project | The company's code repository and release pipeline |

## 10. Build plan

One milestone at a time. Each one ends with something you can see working. The coding agent builds each milestone, and the project owner approves it before the next one starts.

**Part 1: safe reading.** Every database login can only read.

| # | Build | Done when |
| --- | --- | --- |
| 1 | Docker with one sample SQL Server database, made-up data, and a read-only login | The login can read a table, and a delete is refused by the database |
| 2 | The first connector and the guardrails. No AI yet: we type the queries by hand. Traces from every step. | Every safety test about queries passes, and we know whether to use the driver, Trino or MCP Toolbox |
| 3 | Masking in the query, the final PII check, the audit log that can only be added to, and the limits with their ceilings | No made-up private value ever comes back, `TOO_BIG` works, and an old audit record can't be changed |
| 4 | The ready-made templates: list objects, describe a table, get a definition, relationships, column profile, with the secret scan | The templates work on the sample database, a private column's profile shows no real values, and a made-up password in a procedure is hidden |
| 5 | The front door: MCP for agents and a plain web API, with a stand-in sign-in and the contract with reason codes | An agent signs in and gets governed results from the templates. The knowledge base can start using Safe Query here. |
| 6 | The LangGraph flow and the four main agents: Context finder, Query writer, Query checker and Result checker, on Ollama. Langfuse, a small catalog file and the 20 test questions. | The 20 questions run, we have a first score, and the prompt injection tests pass |
| 7 | The Explainer, the Label helper, and the feedback loop with "report wrong" and verified examples | Answers come with a summary, a reported mistake becomes an example and a test, and the Label helper's suggestions wait for a person |
| 8 | A second source: Oracle | The same tests pass, and only the connector, templates and allowed functions were added |
| 9 | The Query Monitor: background jobs, mail, Stop this request and Stop everything, and the Ops helper | A slow test query sends one mail and can be stopped, Stop everything stops all requests until Resume, and the Ops helper explains a failure |
| 10 | The control dashboard, with the settings page and the "This is wrong" button | The manager can sign in, follow a request live, read the plain-words details, stop it, and report a wrong answer |

Snowflake and Elasticsearch connectors come after Oracle, each as its own milestone.

**Part 2: safe changes.** Some logins may also change data.

| # | Build | Done when |
| --- | --- | --- |
| 11 | Roles and the change switches on the settings page, greyed out where the login doesn't allow them | A switch can't give more power than the login, and every switch change is recorded |
| 12 | The change flow: preview, the change all in one piece, the check, and undo | A test change runs, and a stopped or mismatched change is fully undone |
| 13 | Approvals: mails with links, the My approvals inbox, Approve and Reject, with LangGraph pausing the request | A change runs only after enough approvals, self-approval and changed queries are refused, and a paused request survives a restart |
| 14 | Backups: the backup space, Undo from a backup, expiry with a reminder mail | A deleted row can be put back from its backup, and expired backups are removed by the rules |

Why this order: the guardrails come before everything else, so nothing is ever connected to a database without protection. The templates come before the AI agents, because the knowledge base needs them first and they need no AI. The four main agents come before the helpers, because they do the core work. Changes come only after reading is proven safe.

## 11. The demo in Docker

| Container | What it is |
| --- | --- |
| safe-query | Our code: the front door, the LangGraph flow and the agents |
| safe-query-dashboard | The control dashboard, from milestone 10 |
| safe-query-db | Its own PostgreSQL database, also holding LangGraph's saved state |
| sample-sqlserver | SQL Server Developer edition |
| sample-oracle | Oracle Database Free, from milestone 8 |
| ollama | The local AI model, from milestone 6. Or the Ollama already on the laptop. |
| langfuse | Langfuse and the containers it needs, from milestone 6 |
| storage | Azurite, the local copy of Azure Blob Storage |
| traces | Aspire Dashboard, for developers |
| sign-in | A stand-in for the company's single sign-on, with made-up users, from milestone 5 |
| test-mail | Mailpit, a pretend mailbox, so no real mail is sent |

Snowflake is a cloud service and can't run in Docker. It needs a company or trial account.

## 12. Open questions about tools and the cloud

- Which AI model is allowed, and is it Azure OpenAI?
- Which coding agent may the company use, and how do its changes reach the release pipeline?
- Does the company give us Azure Database for PostgreSQL, or another database?
- Will the big agentic project run a shared Langfuse, and who runs its ClickHouse in Azure?
- Which mail service should the Query Monitor use?
- Will passwords be kept in Azure Key Vault?
- Do people sign in with Microsoft Entra ID, and which groups should mean approver, manager and tech lead?
- Which of our databases accept a cloud identity (managed identity) instead of a password?
- Does the company already use Microsoft Purview?
- Must every container come from the company's own registry?
- Part 2: where may the backup space live?
- Docker Desktop needs a paid licence at larger companies (not checked). Does the company run containers some other way?

## 13. Sources

Checked on Dec 21, 2026.

- [MCP Toolbox on GitHub](https://github.com/googleapis/mcp-toolbox) and its [README](https://raw.githubusercontent.com/googleapis/mcp-toolbox/main/README.md)
- [LangGraph human in the loop](https://docs.langchain.com/oss/python/langgraph/human-in-the-loop), [LangGraph checkpointers](https://docs.langchain.com/oss/python/langgraph/checkpointers), [a report on paused approvals getting lost](https://hackernoon.com/agent-graph-engineering-part-7-why-langgraph-interrupt-can-fail-silently-in-production)
- [Langfuse self-hosting](https://langfuse.com/self-hosting), [Langfuse scaling](https://langfuse.com/self-hosting/configuration/scaling.md), [Langfuse open source](https://langfuse.com/open-source)
- [Trino connectors](https://trino.io/docs/current/connector), [Trino OPA access control](https://trino.io/docs/current/security/opa-access-control.html), [Trino client REST API](https://trino.io/docs/current/develop/client-protocol.html)
- [OpenMetadata SQL Server](https://docs.open-metadata.org/v2.0.x/connectors/database/mssql.md), [Oracle](https://docs.open-metadata.org/v2.1.x-SNAPSHOT/connectors/database/oracle.md), [Snowflake](https://docs.open-metadata.org/v2.0.x/connectors/database/snowflake.md)
- [Container Apps sign-in with Entra ID](https://learn.microsoft.com/en-us/azure/container-apps/authentication-entra), [Container Apps MCP sign-in](https://learn.microsoft.com/en-us/azure/container-apps/mcp-authentication)
- [Durable Task Scheduler](https://learn.microsoft.com/en-au/azure/durable-task/scheduler/develop-with-durable-task-scheduler), [Dapr on Container Apps](https://learn.microsoft.com/en-us/answers/questions/5666533/do-azure-container-apps-support-dapr-workflows)
- [Purview data sources](https://learn.microsoft.com/en-sg/purview/data-map-data-sources)
- [WrenAI licence](https://github.com/Canner/WrenAI/blob/main/LICENSE)
- [Open WebUI on LibreChat](https://docs.openwebui.com/alternatives/librechat.md)
- [MCP gateway comparison](https://cortex-gateway.dev/alternatives/open-source-mcp-gateways/)
- [Container Apps local testing](https://learn.microsoft.com/en-us/azure/container-apps/express-local-testing)
- [OpenTelemetry in Container Apps](https://learn.microsoft.com/azure/container-apps/opentelemetry-agents)
- [Aspire Dashboard for Python](https://learn.microsoft.com/en-us/dotnet/aspire/fundamentals/dashboard/standalone-for-python) and [its images](https://aspire.dev/dashboard/standalone/)
- [Azurite in Docker](https://oneuptime.com/blog/post/2026-02-08-how-to-run-azurite-in-docker-for-azure-storage-emulation/view)
- [Service Bus emulator](https://learn.microsoft.com/en-us/azure/service-bus-messaging/overview-emulator), [Event Hubs emulator](https://learn.microsoft.com/en-us/azure/event-hubs/overview-emulator), [Cosmos DB emulator](https://learn.microsoft.com/en-us/azure/cosmos-db/how-to-develop-emulator)
- [Key Vault community emulator](https://github.com/nagyesta/lowkey-vault)

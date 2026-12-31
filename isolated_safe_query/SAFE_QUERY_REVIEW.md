# Safe Query: review against current agentic AI practice

Dec 23, 2026

This review answers three comments:

1. **Manager:** make it as agentic as possible, with as little coding and developer work as possible.
2. **Manager:** the screen is too technical and hard to follow, and developers aren't served well either.
3. **Team lead:** many of the latest agentic AI concepts aren't used. Name at least 15, and say why.

It is based on reading the design, the code, the saved test results and screenshots, and on a web search. The system was not started for this review.

## 1. The short answer

| Comment | Fair? | In one line |
| --- | --- | --- |
| Not agentic enough | **Mostly yes** | Safe Query is an **agentic workflow**: AI does the judging, but a fixed path decides every step. |
| Too much developer work | **Partly** | Nobody hand-writes code, but adding a new agent, team or database still means editing files. |
| Screen too technical | **Yes** | It shows how the system works inside, not what happened and what needs doing. |
| Latest concepts missing | **Yes** | Section 6 lists 25. Some were left out on purpose, many are simply gaps. |

**One thing to hold firm on:** the safety rules (guardrails, masking, audit, stop, approvals, backups) should stay fixed rules. **Make it agentic around the guardrails, not through them.**

## 2. Workflow or agent?

A widely used definition ([Anthropic](https://www.anthropic.com/engineering/building-effective-agents)):

| | Workflow | Agent |
| --- | --- | --- |
| Who decides the next step | A path written in advance | The AI itself |
| Tools | Called by the path | The AI chooses which and when |
| Good for | Well-defined, predictable work | Open work where the steps aren't known |

Safe Query is on the workflow side. Each of the seven AI agents answers in one go, has no tools, remembers nothing and never chooses the next step. That is why it can look "not agentic", even though AI does the thinking.

The same source advises using the simplest design that works. So the goal is not to make everything an agent. It is to use real agents where the work is open-ended (finding data, learning a new database, explaining), and keep the fixed path where a mistake costs real data.

## 3. What is already good

Keep these, and say them out loud:

- **Agents can't act.** They only suggest. This is a strong answer to hidden instructions in data.
- **Two locks:** the database login and the guardrails.
- **A request waiting for approval is saved** and carries on after a restart.
- **Records, stop buttons, approvals and backups** are built and tested.
- **Tests:** the last saved score is 21 of 21 questions, and the last full test run passed 256 of 256.

The design names 13 concepts. It also uses these without naming them:

| Concept | Where |
| --- | --- |
| Evaluator-optimizer loop | A checker says no, the writer tries again (at most 3 times) |
| Durable execution | Saved request state, resumed after a restart |
| Interrupt and resume | The pause for approvals |
| Structured output | Every agent must answer in a fixed shape |
| Spec-driven development | The design document came first, then a coding agent built to it |
| Graph engineering (a new and loosely defined term) | The flow is an explicit graph of agents, rules and people |

## 4. Coding and developer work

"No hand-written code" is true today. "Little code, and no developer for everyday changes" is not yet.

The app is about **6,800 lines of Python**, with about 2,600 more lines of tests. A coding agent wrote it, but someone still has to review and look after it.

| Everyday need | Today | Should be |
| --- | --- | --- |
| Add an agent or team, or give it tables | Edit a settings file and load it | A page where the manager adds it (its sign-in still comes from DevOps) |
| Change who can approve | Edit a file | The same page, or the company's groups |
| Add a database of a known kind | Edit source, catalog, label and access files | An onboarding agent drafts them all, a person approves |
| Add a new kind of database | A new connector and templates | Still a coding agent's job, with review |
| Label new private columns | They stay hidden, and nothing asks the helper to label them | Happens by itself when a column appears |
| Improve an agent that gets things wrong | A coding agent edits its instructions | A tool proposes new instructions, tests score them, a person approves |

## 5. Gaps found in the build

These were found by reading the code. They should be fixed whatever else is decided.

| # | Finding | Why it matters | Where |
| --- | --- | --- | --- |
| 1 | **The Label helper never runs on its own.** Nothing in the running system calls it, so the Label suggestions page stays empty. | One of the seven agents is not doing its job | `label_helper.py`, `suggest_all` |
| 2 | **The Context finder's "I can't match this" answer is ignored.** If it picks no table, the first 6 allowed tables are used. If its answer is unreadable, the record even says every table was used. | The design says it should say so. Guessing can give a wrong answer. | `flow.py`, `context`; `catalog.py`, `package` |
| 3 | **A new agent or team can't be added on the settings page**, although design section 29 says it can. | A promise that isn't kept, and it needs a developer | `store/migrate.py`, `config/access_seed.yaml` |
| 4 | **The Context finder reads every allowed table at once**, into a small model window (8,192 tokens). | On a real database with hundreds of tables, the list will likely be cut off. This is an estimate, not tested. | `agents/__init__.py`, `catalog.py` |
| 5 | **Verified examples are matched by shared words.** | The same question asked in other words misses its example | `flow.py`, `_examples` |
| 6 | **The tests are thin and run by hand.** 21 questions, all on SQL Server. The project has no automatic build pipeline, although the design says tests run after every change. | 21 of 21 does not show how it will do on real data | `evals/questions.yaml` |

## 6. Twenty-five concepts not used, or only partly

**Why** says whether it was left out **on purpose** or is a **gap**. "Gap" includes things nobody considered.

### Agents that act

| # | Concept | What it means | Why not in Safe Query | Verdict |
| --- | --- | --- | --- | --- |
| 1 | **Tool use and the agent loop** | The AI picks a tool, reads the result, decides what next | On purpose: agents without tools can't be tricked into acting | **Add now**, read-only tools only |
| 2 | **Planning** | Break a big question into steps | On purpose: one request, one query | Add later |
| 3 | **Dynamic orchestration** (a lead agent with workers) | The AI decides which helpers to use | On purpose: fixed arrows, so no step can be skipped | Only for discovery, never for safety steps |
| 4 | **Ambient agents** | Agents that wake up when something happens, not only when asked | Gap: everything waits for a request or a person | **Add now** (new table, repeated failures) |
| 5 | **Code execution ("code mode")** | The AI writes a program to do the work | On purpose: AI-written code is never run | Keep out |
| 6 | **Several tries and a vote** | Write several queries, keep the one that holds up | Gap: only one is written | Add for hard questions |

### Knowledge and context

| # | Concept | What it means | Why not in Safe Query | Verdict |
| --- | --- | --- | --- | --- |
| 7 | **Agent memory** | Remembering facts, past cases and better ways of working | Gap: the design left memory to the calling agents | Add, with a person approving what is stored |
| 8 | **Agentic retrieval (RAG)** | The agent searches by meaning, and searches again if needed | Gap: the whole list is loaded, examples matched by words | **Add now** |
| 9 | **Semantic layer** | One agreed definition of each business measure | Gap: waiting for the knowledge base | Add later |
| 10 | **Knowledge graph or context graph** | How tables, terms and jobs connect | Joins are a short list in a file | With the knowledge base |
| 11 | **Agent Skills** ([open format](https://agentskills.io/home)) | Know-how in folders, loaded only when needed | Gap: plain instruction files, database habits in settings | **Add now**, one skill per kind of database |
| 12 | **Just-in-time context** | The agent fetches detail only when it needs it | Follows from having no tools | Comes with number 1 |

### Connecting with other agents and screens

| # | Concept | What it means | Why not in Safe Query | Verdict |
| --- | --- | --- | --- | --- |
| 13 | **A2A** (Agent2Agent) | A standard way for agents to find and ask each other | Gap: only MCP and a web API | Add when another team needs it |
| 14 | **MCP Tasks** | A standard way to handle long jobs | It has its own job numbers | Add later |
| 15 | **MCP elicitation** | The server asks the caller a question and carries on | It returns "need more info" and the caller starts again | Add |
| 16 | **MCP Apps** | A small screen shown inside the caller's chat | Not considered | Add later, for approvals |
| 17 | **Generative UI** (AG-UI, A2UI) | The agent builds the view that fits the question | Not considered: fixed pages | Later |

MCP's [July 2026 version](https://blog.modelcontextprotocol.io/posts/2026-07-28/) made the protocol stateless, and Safe Query's MCP door already runs that way. Tasks is now an add-on to the protocol.

### Getting better and being trusted

| # | Concept | What it means | Why not in Safe Query | Verdict |
| --- | --- | --- | --- | --- |
| 18 | **Self-improving instructions** | A tool rewrites instructions and keeps what scores better | On purpose while running. Not tried offline. | **Add offline**, a person approves |
| 19 | **Online evals** | An AI grades a sample of real answers all the time | Gap: only a fixed test list | **Add now** |
| 20 | **AI red teaming and simulation** | An agent invents attacks and odd requests | Gap: attack tests are a fixed list | Add later |
| 21 | **Guardian agent** | An agent that watches other agents for odd behaviour | Not considered | Add later, it may only flag or stop |
| 22 | **First-class agent identity** | Each agent is a managed identity of its own kind | Made-up stand-in sign-in; needs the company's system | At work |
| 23 | **Model routing** | A small model for easy work, a strong one for hard work | Gap: one model for every agent | Add later |

### Less code

| # | Concept | What it means | Why not in Safe Query | Verdict |
| --- | --- | --- | --- | --- |
| 24 | **Declarative or low-code agents** | Agents and flows described in settings or drawn, not programmed | Built as a Python graph | **Compare** before adding more code |
| 25 | **Ready-made data agents from the database vendors** | Snowflake, Oracle and Microsoft offer their own | Partly checked (see below) | **Compare**, Snowflake first |

On number 25: the build notes already looked at Google's MCP Toolbox and Microsoft's SQL MCP Server, and rejected both. Microsoft's [does not turn plain words into queries](https://learn.microsoft.com/en-us/azure/data-api-builder/mcp/overview) and the notes say it doesn't cover Oracle or Snowflake. Not covered in the notes: Snowflake's [Cortex Agents](https://docs.snowflake.com/release-notes/2026/other/2026-08-28-cortex-analyst-transition-cortex-agents) and [managed MCP server](https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-agents-mcp), and Oracle's [MCP server for its cloud database](https://docs.oracle.com/en/cloud/paas/autonomous-database/serverless/adbsb/mcp-server.html). Since the company is moving to Snowflake, this is the biggest possible saving in code.

## 7. The screen

### What is hard today

| Who | Problem |
| --- | --- |
| Manager | The first page is counters and tables of job numbers. Nothing says "this needs you". |
| Manager | Times look like `2026-12-21T15:43:08+00:00`, and codes like `TOO_BIG` show in the list. |
| Manager | Plain words are hidden behind an **Explain** button on every step. |
| Manager | The seven boxes show step names, not what happened. |
| Manager | Settings is about 20 input boxes, each with its own "Why", with times in seconds (14400). |
| Developer | No "how to connect your agent" page and no place to try a request. |
| Developer | No link from a request to its traces or AI records, although both exist. |
| Developer | No page for reason codes, templates, agent instructions or test results. |

### What it should be

| View | Shows |
| --- | --- |
| **Home** | "3 things need you" (approve, confirm a wrong answer, confirm a label), then one sentence about today |
| **A request** | A short story written automatically: "The agent asked for trades per desk. The first query was wrong, the second passed. 3 rows came back." Details folded below. |
| **Settings** | One card per agent: what it may do, in sentences, with one "Edit" button and one reason per save |
| **Developers** | Connect in 3 steps, try-it box, contract, reason codes, links to traces, test results |

A chat box ("why did the last request fail?") would also help managers. The design rejected a chat screen because it adds parts and risk, so that is a decision to reopen, not a small change.

## 8. What to do, in order

| Step | Work | Size | What it shows the manager |
| --- | --- | --- | --- |
| **1** | Fix the six gaps in section 5 | Small to medium | It does what the design says |
| **2** | Give the Context finder and Query writer read-only tools: search the catalog, describe a table, profile a column, estimate a query. A step limit, and the guardrails unchanged. | Medium | Real agents |
| **3** | **Onboarding agent:** point it at a new database, it drafts the catalog, labels, skill and test questions, and a person approves | Large | "The agents handle it" |
| **4** | Redesign the screen (section 7) | Medium | Easy to follow |
| **5** | Memory, search by meaning, online evals, better instructions offline | Medium | It gets better by itself, safely |
| **6** | Compare ready-made platforms (numbers 24 and 25) | Small study | Less code to own |

The study in step 6 is cheap and could change steps 2 and 3, so it is worth doing early for Snowflake.

**What step 2 costs.** Tools give text from the database more chances to reach an agent, so the tools must return only names, meanings and safe summaries, never raw values. It will also be slower: a simple question already takes about 16 seconds on the PC. The small local model may handle a tool loop badly. This has not been tested.

**Decisions needed before building**

- May agents have read-only tools? The design now says "no tools".
- May a manager add agents and teams on the screen?
- Is a chat box wanted?

## 9. What to say

**To the manager:** "Agents will do the finding, learning and explaining. The safety rules stay fixed, because an AI can be talked into things and a rule can't."

**To the team lead:** "Today it is an agentic workflow by design. Here are 25 concepts we don't use, which ones we left out on purpose, and the order we will add the rest."

**If asked why not fully autonomous:** agents that hold tools and can act bring their own known risks, listed in the [OWASP Top 10 for agentic applications](https://www.giskard.ai/knowledge/owasp-top-10-for-agentic-application-2026), such as goal hijack and misuse of access. For company data, especially changes, a fixed path is the safer choice.

## 10. Sources

Read directly:

- [Building effective agents](https://www.anthropic.com/engineering/building-effective-agents) (Dec 2024): workflows and agents
- [Effective context engineering](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents): just-in-time context, memory notes, helpers
- [Code execution with MCP](https://www.anthropic.com/engineering/code-execution-with-mcp)
- [MCP specification, July 2026](https://blog.modelcontextprotocol.io/posts/2026-07-28/)
- [Agent Skills](https://agentskills.io/home)
- [Microsoft SQL MCP Server](https://learn.microsoft.com/en-us/azure/data-api-builder/mcp/overview)

From search results only, so check before quoting:

- [A2A protocol 1.0](https://www.turingpost.com/p/a2a)
- [AG-UI and A2UI](https://docs.ag-ui.com/introduction)
- [Guardian agents (Gartner, abstract only)](https://www.gartner.com/en/documents/7856181)
- [GEPA in production](https://decagon.ai/blog/optimizing-gepa-for-production)
- [Graph engineering](https://www.truefoundry.com/blog/graph-engineering-enterprise-guide)
- [Snowflake and Oracle MCP servers](https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-agents-mcp)

New terms in this field are still settling, and definitions differ between writers.

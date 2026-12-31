# Safe Query: the screens and the agentic AI concepts

Dec 23, 2026

## 1. Why are there so many screens?

The demo on the PC opens six web addresses, but **only one is Safe Query's own screen**: the dashboard.

| Screen | For whom | Purpose | At work |
| --- | --- | --- | --- |
| **Dashboard** | Manager, leads, approvers | Watch, approve, stop, set rules | Stays |
| AI records (Langfuse) | Developers | What each agent was asked and answered, and test scores | The big project's shared one |
| Traces | Developers | How long each step took, and errors | The company's monitoring tool |
| API page | Developers | How another program connects | Stays, for developers only |
| Pretend mailbox | Testing only | Shows mails without sending them | Removed: company mail |
| Stand-in sign-in | Testing only | Made-up users to sign in with | Removed: company sign-in |

**So a manager needs one screen.**

### Inside the dashboard

| Page | The question it answers | Now under |
| --- | --- | --- |
| Requests (first page) | What is happening now? Stop something? | **Requests** |
| One request | What happened to this one, step by step? | **Requests** |
| My approvals | Which data changes are waiting for my yes? | **Needs you** |
| Reported wrong | Which answers did someone say were wrong? | **Needs you** |
| Label suggestions | Is this column private? The agent asks a person to confirm. | **Needs you** |
| Backups | Can a change be undone? | **Requests** (a link on that page) |
| Settings | What may each agent do? | **Settings** |

**Done:** three menu items instead of six (**Needs you, Requests, Settings**). Every page says in one line what it is for, each request starts with a short story in plain words, and a **How it works** page shows the concepts below.

## 2. Are the latest concepts applied?

**14 are applied: 13 well, 1 in a basic form.** More are not applied yet (section 3).

| Concept | In simple words | How Safe Query does it | Done by | Level |
| --- | --- | --- | --- | --- |
| **Harness engineering** | The frame around the AI that makes it reliable | Fixed order of steps, limits, records, stop buttons | Fixed rules | Good |
| **Loop engineering** | Try, check, try again, know when to stop | A rejected query is rewritten, at most 3 times. A helper also looks for unlabelled columns every hour, by itself | Agents, with the limits set by rules | Good |
| **Evals** | An exam for the AI | 40 test questions on both databases. Fewer than 9 in 10 right fails the run. One command runs everything | Agents answer, rules mark | Good |
| **Prompt engineering** | Clear instructions | Each agent has its own, with versions | Agents follow them | Good |
| **Context engineering** | Give the AI only what it needs | A Context finder picks the tables, only from what the asker may see. A long list is first shortened by meaning | Agent and fixed rules | Good |
| **Multi-agent orchestration** | Several agents, one flow | Seven agents, one job each, all running by themselves | Agents | Good |
| **LLM-as-a-judge** | AI checks AI | Query checker and Result checker | Agents | Good |
| **Guardrails** | Rules the AI can't get around | Checks on every query, private data hidden | Fixed rules | Good |
| **Least agency** | Least power needed | Agents can only suggest, never act | By design | Good |
| **Human in the loop** | People can step in | Approvals and stop buttons | People | Good |
| **Human feedback loop** | Learn from mistakes | "This is wrong" becomes an example and a test | People and agents | Good |
| **Observability** | See what every agent did | A record of every step | Fixed rules | Good |
| **MCP** | A standard plug for AI agents | Other teams' agents connect through it or through a web address. There is a sample agent and a guide | Fixed rules | Good |
| **Search by meaning** | Finds things that mean the same, in other words | Past checked examples are found by meaning | A small local model | Basic |

## 3. What is not applied yet

The ones a manager is most likely to read about:

| Concept | In simple words |
| --- | --- |
| Tool-using agents | The agent chooses what to look up, and when |
| Planning | The agent splits a big question into steps |
| Agent memory | It remembers earlier conversations and work |
| Agentic retrieval (RAG) | It decides what to search for, and searches again |
| Agent Skills | Know-how it loads only when needed |
| Ambient agents | It starts work by itself when something changes |
| Online evals | Real answers are graded all the time |
| Self-improving instructions | It proposes better instructions for a person to approve |
| A2A | Agents from other teams talk to it directly |

The full list of 25, with the reason for each, is in `SAFE_QUERY_REVIEW.md`.

## 4. "It should be done by agentic AI"

| | Today |
| --- | --- |
| **Who built it?** | A coding agent wrote it. No code was written by hand. |
| **Who does the thinking while it runs?** | Seven AI agents: find, write, check, explain. |
| **Who keeps it safe?** | Fixed rules, on purpose. |

The harness and guardrails **can't** be run by the agents themselves. They are what holds the agents. If an AI could change them, a clever sentence hidden in the data could switch safety off.

Labelling new columns now happens by itself, and a person confirms.

**What can move to agents next:** learning a new database, and looking up what they need with read-only tools.

## 5. Trying it, and other teams

| Question | Answer |
| --- | --- |
| **Can we try it?** | Yes. A manager switches on the **Try it** page on the Settings page. Managers and tech leads type questions there. Switch it off after testing. |
| **Can other teams' agents use it?** | Yes. DevOps gives each agent its own sign-in, and a manager ticks its tables on the Agents page. The guide is `app/examples/CONNECT_YOUR_AGENT.md`. |
| **Is it a chat?** | No. It is built for agents. The Try it page asks one question at a time and remembers nothing. |

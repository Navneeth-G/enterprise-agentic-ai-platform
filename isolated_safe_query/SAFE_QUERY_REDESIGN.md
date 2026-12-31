# Safe Query: the redesign

Dec 23, 2026. **A draft for approval. Nothing in it is built yet.**

## 1. Purpose

> **Any team's AI agent gets answers from company data safely, and people can see and control every step.**

Every screen and every agent has to serve that sentence. What does not serve it is left out or folded away.

## 2. What is wrong today

| Who | Problem |
| --- | --- |
| People who are not technical | The first page is counters and tables of job numbers. It does not say whether all is well. Technical and simple things share the same pages. |
| Developers | To see why something happened they open the dashboard, then the AI records tool, then the traces tool, each with its own look and sign-in. |
| Both | No history. Nobody can see whether it is getting slower, failing more, or answering worse. |
| The agents | They follow fixed steps. None can look something up, plan, or learn from how it did. |

## 3. Goals

| Goal | How we will know |
| --- | --- |
| A person with no training understands the state of Safe Query | In under a minute on the first page they can say: is it working, what needs me, what did it do today |
| A developer finds why any request failed, without another tool | One page shows every step, agent, look-up, time, token and error |
| Quality can be seen over time | Test scores and live grades are kept and drawn as a trend |
| The agents think for themselves where that is safe | They choose what to look up, plan, grade their work and suggest fixes |
| Nothing gets less safe | Every existing safety test still passes, and the test score does not fall below 9 in 10 |

**Not part of this:** a chat screen, new kinds of database, the helper that learns a new database by itself, and any change to the guardrail checks.

**This would be a failure:** a prettier screen that still needs technical knowledge, an agent that can run or change something on its own, or a dashboard that shows real rows.

## 4. Two views

Which view a person gets comes from their sign-in group. Developers and tech leads can switch between both.

| View | For | Pages |
| --- | --- | --- |
| **Simple** | Managers, approvers, data owners, viewers | Home, Needs you, Activity, Settings, How it works |
| **Developer** | Developers, tech leads | Requests, Agents, Quality, Health, Connect |

### 4.1 Simple view: Home

```text
  All is well. Safe Query is answering.                        [ Stop everything ]

  NEEDS YOU (2)
    A change to 1 row in desk targets waits for your approval        [ Look ]
    Somebody said an answer was wrong                                [ Look ]

  TODAY
    41 questions answered      5 refused, to keep data safe      1 could not be done
    Private values were hidden in 12 answers

  LAST 14 DAYS   answered ▁▂▃▅▄▆▇      quality ▆▆▇▇▇▇▇ (39 of 41 test questions)

  WHAT HAPPENED JUST NOW
    The knowledge base team asked how many desks there are. Answered.        10:42
    The reporting team asked for client names. Answered, names hidden.       10:40
```

- The first line is one sentence: all is well, or what is wrong and who is looking at it.
- Activity is told in sentences. Job numbers, codes and query text do not appear in this view.
- "Why?" on any item opens its story: what was asked, what happened, how it ended.

### 4.2 Developer view: one request

```text
  q-2d3ebc1c92   Answered   42.1 s   6,310 tokens   try 1 of 3        [ Ask again ] [ Add to tests ]

  TIMELINE
    Context finder    ████████            8.2 s   looked up: search "trades", describe TRADES
    Query writer              ███████████ 11.0 s
    Guardrails                           ▏0.1 s   14 of 14 checks passed
    Query checker                         ████    4.3 s
    Run                                       ▏   0.2 s
    Result checker and Explainer               ████████  9.8 s

  SELECTED: Query writer
    Given      request, 2 tables, 1 past example          (open to read)
    Answered   the query, with its assumptions            (open to read)
    Model      qwen3:8b, instructions version 5
```

| Page | What it shows | What a developer can do |
| --- | --- | --- |
| **Requests** | Every request, searchable by agent, status, reason and date | Open, stop, continue, ask again, add to the test questions after confirming the right query |
| **Agents** | Each agent of Safe Query: its job, instructions and version, calls, failures, time, tokens, live grade | Read the instructions, see its worst recent cases |
| **Quality** | Test runs over time, live grades, failed cases, suggested improvements | Run the test questions, approve or turn down a suggestion |
| **Health** | Database, AI model, sign-in, mail and storage: up or down. Failures by reason. Slowest steps | See the error behind a failure |
| **Connect** | How another team connects, the try page, the contract, the reason codes | Try a question, copy the steps |

**The data rule stays.** What an agent was given and answered is shown in full, except that **result rows are never stored or shown** ("4 rows, not shown") and private values are hidden.

**Ask again** runs the same question with the same agent's tables, and records who pressed it. The developer sees the steps, never the rows.

## 5. Observability

Safe Query keeps its own record, so the two views need no outside tool.

| Recorded | New or existing | Used for |
| --- | --- | --- |
| Each step: when, how long, decision, reason | Existing | Timeline, stories |
| Each agent call: agent, instructions version, model, time, tokens, look-ups, what it was given and answered (rows removed) | New | Developer view |
| Each test run and its failed cases | New (only the latest score is kept today) | Trends, Quality |
| Each live grade | New | Trends, Quality, Needs you |
| Up or down for each part, checked every minute | New | Home, Health |

The AI records tool and the traces tool stay as optional extras for developers who want them.

The record of agent calls is kept for 90 days (my call). The audit log is kept as it is today.

**Cost** is shown as tokens. A price per token can be set at work to show money. The local model costs nothing per question.

## 6. The agents

**Rules that do not change:** fixed rules check and run every query, private values are hidden, people approve changes, and Safe Query never changes its own rules or instructions while it runs.

**One rule changes, and it needs a yes.** The design says agents have no tools. It becomes: **agents may use read-only look-up tools.** A tool can return table names, meanings and safe summaries, only inside the asker's role. It can never run a query, change anything, or return a value from the data.

| Upgrade | What it does | Limits |
| --- | --- | --- |
| **Look things up** | The Context finder searches the catalog, describes a table and reads a column's counts (never its values) until it has what it needs | At most 6 look-ups. Only the asker's tables |
| **Plan** | A question with several parts is split into steps, and the answers are put together. The plan is shown to people | Reading only, at most 3 parts, each through all seven steps. Only when the asking agent turns it on, so other callers see no change |
| **Grade live answers** | A new **Grader** agent marks real answers: does it answer the question, does the summary match the result. A low mark appears in Needs you | It sees only the hidden-value result. It marks, it never changes an answer |
| **Suggest improvements** | A new **Improver** agent reads failures, low marks and reports, and proposes a meaning, an example, a test question or better instructions | Runs once a day or on demand. A person approves each one. New instructions are released the normal way, never applied while running |

Each upgrade has its own switch on the Settings page. With a switch off, Safe Query behaves as it does today.

## 7. Order of work

You see and accept each stage before the next one starts.

| Stage | What is built | What you can see at the end |
| --- | --- | --- |
| **1. Records** | Agent calls, test history, part health | Nothing new on screen yet |
| **2. Developer view** | Requests with timeline, Agents, Quality, Health, Connect | The full detail in one place |
| **3. Simple view** | Home, Activity, plain sentences, trends | What a manager sees |
| **4. Prove look-ups** | A short trial: can the local model use tools reliably? | A yes or no, with numbers |
| **5. Agents** | Look-ups, planning, grading, improvements | The agents doing more by themselves |

## 8. Approaches considered

| Approach | Good | Bad | Picked |
| --- | --- | --- | --- |
| Screens, then agents | Visible early, then real agent behaviour | The biggest job | **Yes** |
| Screens only | Smaller and safer | The agents work as before | No |
| Ready-made monitoring tools and one new manager screen | Least code | Several tools and sign-ins, which is today's problem | No |

## 9. Choices made here for you to check

| Choice | Why | If you want otherwise |
| --- | --- | --- |
| Screens stay in Python, with no React | One language and no second build system, so less to maintain | Say React, and stages 2 and 3 grow |
| Developers come before managers in the order | The new records can be checked there first | Swap stages 2 and 3 |
| Look-ups only for the Context finder at first | One place to prove it before spreading it | Add the Query writer later |
| Every answer is graded on the PC, 1 in 10 at work | Grading costs a model call each time | Change the number on the Settings page |
| Charts are simple trend lines drawn by Safe Query itself | No new library | Name the chart tool the company uses |

## 10. Risks

| Risk | What we do |
| --- | --- |
| The local model is slow or poor at using tools | Stage 4 proves it first. If it fails, look-ups stay switched off on the PC until a stronger model is allowed |
| Tools give text from the database another way to reach an agent | Same rule as today: everything read is information, never an instruction. Attack tests are added for each tool |
| Grading and planning make answers slower and dearer | Both have switches and limits, and their time and tokens are shown |
| Keeping what agents were given adds sensitive records | Rows are removed and private values hidden before anything is saved |

## 11. Left to the builder

Colours and layout, table and page names inside the code, how trends are drawn, and the order of work inside a stage.

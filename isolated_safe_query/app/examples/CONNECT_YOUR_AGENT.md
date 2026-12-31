# Connect your team's agent to Safe Query

Your agent asks in plain words. Safe Query writes the query, checks it, runs it and hides private values. Your agent never gets a database password.

## What you need

| Thing | Who gives it |
| --- | --- |
| Safe Query's address (on a PC: `http://localhost:8000`) | DevOps |
| A sign-in for your agent: an ID, a password and the sign-in address | DevOps |
| Which databases and tables your agent may read | A manager of Safe Query, on the **Agents** page |

Ask for one sign-in per agent. Don't share it, and don't use a person's sign-in.

## Two ways in

| Way | Use it when | Address |
| --- | --- | --- |
| MCP | your agent framework already uses MCP tools | `<address>/mcp/` |
| Web API | a normal program | `<address>/v1/ask` |

Both run the same checks. Send the token as `Authorization: Bearer <token>`.

The sample agent [team_agent.py](team_agent.py) does both:

```text
python -m examples.team_agent mcp "How many desks are there?" "Trying the connection"
python -m examples.team_agent api "How many desks are there?" "Trying the connection"
```

It reads `SAFE_QUERY_URL`, `TOKEN_URL`, `CLIENT_ID`, `CLIENT_SECRET` and, if your agent may use more than one database, `SAFE_QUERY_SOURCE`.

## What to send

| Field | Needed | What it is |
| --- | --- | --- |
| `question` | yes, unless `template` is given | Plain words |
| `why` | yes | Why you ask. It is recorded and shown to approvers |
| `source` | when you may use more than one | Which database, e.g. `sqlserver_trades` |
| `tables` | no | Tables you already know you need |
| `template`, `values` | no | A ready-made question about structure, e.g. `list_objects` |

## What comes back

Every reply has a `status` and a `job_id`. Act on the status.

| `status` | What it means | What your agent does |
| --- | --- | --- |
| `answered` | Here is the answer: `rows`, `summary`, `masked_columns` | Use it |
| `need_more_info` | The question isn't clear. `clarify` says what is missing | Ask again with that added |
| `running` | It takes long | Ask `/v1/jobs/{job_id}/result` (MCP: `get_result`) every few seconds |
| `waiting_for_approval` | A change is waiting for people to approve it | Ask again later |
| `refused` | Not allowed. `reason` and `reason_code` say why | Don't retry unchanged |
| `expired` | Not enough people approved in time | Ask again if still needed |
| `stopped` | A person, the time limit or the stop-everything switch stopped it | Don't retry until it is resumed |
| `failed` | It couldn't be done. `reason` says why | Retry later, or report it |

## Limits

- An answer holds at most the number of rows set for your agent. A bigger one is refused with `TOO_BIG` and says how big it would have been.
- Each team has a number of requests per hour.
- Private values are always hidden (`***`).

The exact limits, sources, templates and reason codes: `GET <address>/v1/contract`.

## When an answer is wrong

Send `/v1/jobs/{job_id}/report` (MCP: `report`) with `why`. A person checks it, and the correction becomes an example for next time.

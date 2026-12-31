# Safe Query Redesign Implementation Plan

Dec 23, 2026. **Status: waiting for review. Nothing is built yet.**

> **For the coding agent:** work task by task, in order, test first: write the test, see it fail, make it pass, commit. Use the `superpowers:executing-plans` or `superpowers:subagent-driven-development` skill. Stop at the end of each stage and show the user what changed.

**Goal:** Safe Query keeps its own record of what its agents do, shows it in a developer view and a plain view, and then lets the agents look things up, plan, grade and suggest.

**Architecture:** New records go into Safe Query's own PostgreSQL. The dashboard stays server-rendered (FastAPI and Jinja2). Long jobs started from a screen go into a small work queue that the front door service picks up. Every agent upgrade sits behind a switch that is off at first.

**Tech stack:** Python, FastAPI, Jinja2, LangGraph, langchain-ollama 1.2.0, PostgreSQL, pytest. All in Docker. No new packages.

**Spec:** [SAFE_QUERY_REDESIGN.md](SAFE_QUERY_REDESIGN.md)

## In plain words

| Stage | Tasks | What you see at the end |
| --- | --- | --- |
| 1. Records | 1 to 3 | Nothing new on screen. Safe Query starts remembering |
| 2. Developer view | 4 to 10 | Requests with a timeline, Agents, Quality, Health, Connect |
| 3. Simple view | 11 to 12 | Home and Activity in plain sentences |
| 4. Prove look-ups | 13 to 14 | Numbers that say whether the local model can use tools |
| 5. Agents | 15 to 19 | Look-ups, grading, planning, improvements |

## Global Constraints

- Purpose, on which every choice rests: "Any team's AI agent gets answers from company data safely, and people can see and control every step."
- Fixed rules check and run every query, private values are hidden, people approve changes, and Safe Query never changes its own rules or instructions while it runs.
- **Result rows are never stored or shown** in any new record or screen ("4 rows, not shown"). Private values are hidden before anything is saved.
- Every new upgrade has a switch, **off at first**. With it off, Safe Query behaves as it does today.
- Every existing safety test still passes, and the test-question score stays at or above 9 in 10.
- Say "fixed rules", not "code", in anything a person reads. Screen words are plain.
- Never name a tool vendor's assistant or the user in any file. Commit messages are plain, with no author or tool lines.
- Work on a local branch `redesign`, made from `fixes`. Never push.
- A database schema file that has been applied is never edited. Each task that needs tables adds the next numbered file in `app/safe_query/store/schema/`.
- No new Python or JavaScript packages. Trend lines are inline SVG drawn by Safe Query.
- Everything runs in Docker. In this plan **`TEST <files>`** means:

```powershell
docker compose up -d --build
```

```powershell
docker compose run --rm tests pytest -p no:cacheprovider -v <files>
```

Paths below are under `app/` unless they start with a top-level name. Tests share the running database, so a test must find its own rows by job number or a unique value.

## Review Focus

1. A request recorded before this work (no agent calls, no test history): pages say "not recorded for this request", never an error. (Task 5)
2. The AI model is down while someone opens Home, Activity or a developer page: the page loads, with fixed sentences. (Task 11)
3. A row value slipping into the records through a sentence an agent wrote from the rows. (Task 1)
4. A very long question, or one holding HTML, shown in activity sentences: shortened and shown as text. (Task 11)
5. A button pressed twice (run the tests, ask again): the work is queued once. (Tasks 6 and 8)

## New files

| File | Job |
| --- | --- |
| `safe_query/records.py` | Saves and reads agent calls; removes rows and private values first |
| `safe_query/health.py` | Checks each part every minute |
| `safe_query/work.py` | The queue for long jobs started from a screen |
| `safe_query/dashboard/dev.py` | Developer view pages |
| `safe_query/dashboard/timeline.py` | One request as a timeline |
| `safe_query/dashboard/home.py` | Home and Activity |
| `safe_query/dashboard/charts.py` | Trend lines |
| `safe_query/lookups.py` | The read-only look-up tools |
| `safe_query/lookup_trial.py` | The stage 4 trial |
| `safe_query/grader.py`, `planner.py`, `improver.py` | One file for each new agent |

---

# Stage 1: Records

### Task 1: Record every agent call

**Files:** Create `safe_query/records.py`, `safe_query/store/schema/007_agent_calls.sql`. Modify `safe_query/agents/__init__.py` (`ask`). Test `tests/test_m19_records.py`.

**Interfaces, produces:**
- Table `agent_calls(call_id, job_id, agent, instructions_version, model, started_at, duration_ms, input_tokens, output_tokens, outcome 'ok'|'unusable'|'unavailable', given jsonb, answered jsonb, lookups jsonb default '[]', created_at)`. `sq_app` may SELECT, INSERT, DELETE (DELETE is for the 90 days).
- `records.safe_copy(value: Any, dialect: str = "tsql") -> Any`
- `records.save_call(job_id, agent, version, model, started_at, duration_ms, input_tokens, output_tokens, outcome, given: dict, answered: dict | None, lookups: list | None = None) -> None`, never raises
- `records.calls_for(job_id: str) -> list[dict]`, oldest first
- `records.drop_old(days: int = 90) -> int`

`safe_copy` rules: a list under a key `rows` becomes `"<n> rows, not shown"`; keys `values`, `smallest`, `largest` become `"not shown"`; under keys `query`, `your_last_query` the query goes through `sql_guard.redact_sql` (dialect from the `context` part when it names one); every other string goes through `audit.hide`. When a call was given rows, its `summary` answer is stored as `"not shown: it describes the rows"`.

- [ ] **Step 1: Write the failing tests**

```python
def fake_model(monkeypatch, content, tokens=(11, 7)):
    # agents.model(think) returns an object whose .bind(format=...).invoke(messages, config=...)
    # returns AIMessage(content=content, usage_metadata={"input_tokens": 11, "output_tokens": 7, "total_tokens": 18})

def test_a_call_is_recorded_with_time_and_tokens(monkeypatch)
    # agents.ask("explainer", agents.Summary, job, note="hello") -> one row: outcome "ok",
    # input_tokens 11, output_tokens 7, duration_ms >= 0, answered == {"summary": "..."}
def test_result_rows_are_never_recorded(monkeypatch)
    # masked_result={"columns": ["desk"], "rows": [{"desk": "ZZ-SECRET-ROW"}]}
    # assert given["masked_result"]["rows"] == "1 rows, not shown"; "ZZ-SECRET-ROW" not in the whole row
def test_a_summary_made_from_rows_is_not_kept(monkeypatch)
    # explainer given masked_result with rows answers "ZZ-SECRET-ROW is the only desk"
def test_private_values_and_query_text_values_are_hidden(monkeypatch, private_values)
    # request holds a made-up client email; query holds WHERE client_name = 'ZZ Person'
def test_an_unusable_answer_is_recorded_as_unusable(monkeypatch)       # still raises AgentAnswerUnusable
def test_a_model_that_is_down_is_recorded_as_unavailable(monkeypatch)  # answered == {"error": "<exception name>"}
def test_a_recording_failure_never_stops_the_request(monkeypatch)      # store.execute raises; ask() still answers
def test_records_older_than_90_days_are_dropped()
```

- [ ] **Step 2:** `TEST tests/test_m19_records.py`. Expected: FAIL, `records` does not exist.
- [ ] **Step 3:** Write the schema file and `records.py`; in `agents.ask` time the call, read `reply.usage_metadata` (may be missing) and call `save_call` on all three outcomes.
- [ ] **Step 4:** `TEST tests/test_m19_records.py tests/test_m6_agents.py`. Expected: PASS.
- [ ] **Step 5:** Commit "Keep a record of every agent call".

### Task 2: Keep the history of test runs

**Files:** Create `safe_query/store/schema/008_test_runs.sql`. Modify `safe_query/evals.py`, `safe_query/dashboard/data.py` (`numbers`). Test `tests/test_m20_history.py`.

**Interfaces, produces:**
- Tables `test_runs(run_id, started_at, finished_at, model, instructions jsonb, right_count, total, per_agent jsonb, asked_by)` and `test_run_cases(run_id, case_id, question, kind, is_right, status, reason_code, query, job_id, seconds)`
- `evals.save_run(report: dict, started_at, asked_by: str) -> int`
- `evals.run(reference_runner, only=None, asked_by="command line")`; a part run (`only`) is not saved
- `evals.runs(limit: int = 30) -> list[dict]`, newest first; `evals.cases(run_id: int) -> list[dict]`

`sample_reference` must log in to the sample SQL Server as `sq_reader` with `SQ_READER_PASSWORD` (as it already does for Oracle), so the front door can run the tests without the admin password. The queries in `test_run_cases` are redacted with `sql_guard.redact_sql`.

- [ ] **Step 1: Failing tests**

```python
def test_a_finished_run_is_kept_with_its_cases()   # save_run(two cases, one wrong) -> runs()[0]["right_count"] == 1
def test_the_dashboard_score_comes_from_the_last_run()  # data.numbers()["score"] == {"right": 1, "total": 2, "when": ...}
def test_reference_queries_run_without_the_admin_login(monkeypatch)
    # monkeypatch.delenv("MSSQL_SA_PASSWORD"); every SQL Server `reference` in evals/questions.yaml still returns
```

- [ ] **Step 2:** `TEST tests/test_m20_history.py`. Expected: FAIL.
- [ ] **Step 3:** Implement. `run` calls `save_run` where it writes the report file today. `numbers()` reads `evals.runs(1)` instead of the report file.
- [ ] **Step 4:** `TEST tests/test_m20_history.py`. Expected: PASS. If a reference query returns different rows as `sq_reader`, record a ruling and keep the admin login for the command line only.
- [ ] **Step 5:** Commit "Keep the history of test runs".

### Task 3: Check each part every minute

**Files:** Create `safe_query/health.py`, `safe_query/store/schema/009_health.sql`. Modify `safe_query/api.py` (`lifespan`), `config/ceilings.yaml` (`health_every_s: 60` under defaults). Test `tests/test_m21_health.py`.

**Interfaces, produces:**
- Tables `part_state(part primary key, up, detail, checked_at, since)` and `part_changes(change_id, part, up, detail, at)`
- `health.checks() -> dict[str, Callable[[], None]]`: one per database source (a real round trip, not the cached structure), `AI model` (Ollama `/api/tags` lists `AI_MODEL` and `AI_EMBED_MODEL`), `Sign-in` (the realm's configuration page), `Mail` (SMTP NOOP), `Audit copies` (the storage container exists). A check raises when down, and each gets at most 10 seconds.
- `health.check_once() -> list[dict]`; `health.latest() -> list[dict]` with `part, up, detail, checked_at, since`
- `health.summary() -> {"ok": bool, "sentence": str}`
- `health.start_loop() -> threading.Event`, which also calls `records.drop_old()` once a day

`sentence`: all up → "All is well. Safe Query is answering."; newest check older than 180 seconds → "Safe Query is not answering."; otherwise "The <part> is not reachable. Some questions will fail until it is back."

- [ ] **Step 1: Failing tests**

```python
def test_a_part_that_fails_is_down_with_its_error(monkeypatch)
def test_a_change_is_kept_once(monkeypatch)              # two down checks -> one row in part_changes
def test_old_checks_mean_safe_query_is_not_answering()
def test_a_hanging_check_does_not_stop_the_others(monkeypatch)
def test_a_detail_never_holds_a_password(monkeypatch)    # an error text containing SQ_READER_PASSWORD is masked
```

- [ ] **Step 2:** `TEST tests/test_m21_health.py`. Expected: FAIL.
- [ ] **Step 3:** Implement; `detail` is the exception's name plus its first 200 characters, with every secret from the environment replaced by `***`.
- [ ] **Step 4:** `TEST tests/test_m21_health.py tests/test_m5_front_door.py`. Expected: PASS.
- [ ] **Step 5:** Commit "Check each part every minute".

**Stage 1 ends here.** Tell the user what is now recorded and wait for their go-ahead.

---

# Stage 2: Developer view

Every developer page is under `/dev/`, is for the groups `developers` and `tech-leads`, and is read-only for everyone else in the sense that they cannot open it.

### Task 4: The developer view and its request list

**Files:** Create `safe_query/dashboard/dev.py`, `templates/dev_requests.html`. Modify `dashboard/__init__.py`, `templates/base.html`, `dashboard/data.py`. Test `tests/test_m22_developer_view.py`.

**Interfaces, produces:**
- `dev.DEVELOPER_GROUPS = ("developers", "tech-leads")`; `dev.developer(request) -> Identity` raises `Refused("NOT_ALLOWED")`. `dev.py` is imported at the end of `dashboard/__init__.py` and uses its `app`, `page`, `person`, `_check_form`, `_back`.
- `GET /view/{name}` (`simple` or `developer`) stores `session["view"]` and goes to that view's first page
- The menu in `base.html` follows the path: under `/dev/` it is Requests, Agents, Quality, Health, Connect and "Simple view"; elsewhere today's menu, plus "Developer view" for developers
- `data.search_requests(agent="", status="", reason="", day_from="", day_to="", page_no=1) -> {"rows": list, "total": int, "pages": int}`, 50 a page, each row with `tokens`
- `GET /dev/requests`

- [ ] **Step 1: Failing tests**

```python
def test_a_developer_sees_every_request_and_its_tokens(developer)
def test_requests_can_be_found_by_status_agent_and_date(developer)
def test_a_date_that_is_not_a_date_is_ignored(developer)       # ?day_from=yesterday -> 200
def test_a_manager_cannot_open_the_developer_view(manager)     # describe("NOT_ALLOWED") shown, no request table
def test_the_menu_follows_the_view(developer)
```

- [ ] **Step 2:** `TEST tests/test_m22_developer_view.py`. Expected: FAIL.
- [ ] **Step 3:** Implement. Reuse the status words and agent display names used by `data.requests`.
- [ ] **Step 4:** `TEST tests/test_m22_developer_view.py tests/test_m10_dashboard.py tests/test_m16_screens.py`. Expected: PASS.
- [ ] **Step 5:** Commit "Add the developer view".

### Task 5: One request as a timeline

**Files:** Create `dashboard/timeline.py`, `templates/dev_request.html`. Modify `dashboard/dev.py`, `dashboard/static/style.css`, `safe_query/flow.py` (`_invoke`), `safe_query/service.py` (`_work`), `config/ceilings.yaml` (`price_per_1k_tokens: 0`). Test `tests/test_m23_timeline.py`.

**Interfaces:**
- Consumes `records.calls_for`
- Produces `timeline.build(job_id: str) -> dict | None`: `{"job", "status", "total_s", "tokens", "money" (None while the price is 0), "tries", "max_tries", "bars": [{"event_id", "step", "name", "actor", "try", "start_pct", "width_pct", "seconds", "decision", "checks_passed", "checks_total", "calls", "lookups"}], "other_calls"}`
- `GET /dev/requests/{job_id}` (`?step=<event_id>` opens what that agent was given and answered)
- An unexpected error is now recorded as a step: step 0, name "error", actor "fixed rule", reason = exception name plus `audit.hide` of its first 500 characters

A call belongs to a bar when its `agent` matches the bar's actor (Context finder → `context_finder`, and so on) and it started between the step's `started_at` and `ended_at`. Calls that match no bar are listed as "Other calls".

- [ ] **Step 1: Failing tests**

```python
def test_the_timeline_shows_each_step_with_time_and_tokens(developer)
def test_every_bar_fits_in_the_line()                        # 0 <= start_pct, start_pct + width_pct <= 100
def test_a_developer_reads_what_an_agent_was_given(developer, private_values)   # assert_nothing_private
def test_an_old_request_says_it_was_not_recorded(developer)  # delete its agent_calls first
def test_a_running_request_refreshes_itself(developer)       # data-status="running"
def test_an_unexpected_error_is_on_the_timeline(monkeypatch) # a node raises ValueError("boom")
```

- [ ] **Step 2:** `TEST tests/test_m23_timeline.py`. Expected: FAIL.
- [ ] **Step 3:** Implement. Stop, continue and report-wrong forms post to the existing `/jobs/{job_id}/...` routes. Keep the links to the AI records and traces tools when their addresses are set.
- [ ] **Step 4:** `TEST tests/test_m23_timeline.py tests/test_m10_dashboard.py`. Expected: PASS.
- [ ] **Step 5:** Commit "Show a request as a timeline".

### Task 6: Ask again, and add to the test questions

**Files:** Create `safe_query/work.py`, `safe_query/store/schema/010_work_requests.sql`. Modify `safe_query/service.py`, `safe_query/feedback.py`, `safe_query/api.py`, `dashboard/dev.py`, `templates/dev_request.html`. Test `tests/test_m24_actions.py`.

**Interfaces, produces:**
- Table `work_requests(request_id, kind 'ask_again'|'test_run'|'improve', job_id, detail jsonb, asked_by, created_at, started_at, finished_at, error)`
- `work.add(kind: str, asked_by: str, detail: dict | None = None, job_id: str | None = None) -> int | None` (None when one of the same kind and `detail` is already waiting or running)
- `work.run_one() -> bool`; `work.start_loop() -> threading.Event` looks every 2 seconds and runs each kind in its own thread, one at a time per kind. `work.HANDLERS: dict[str, Callable[[dict], None]]`
- `service.ask(identity, req, job_id: str | None = None)`
- `feedback.add_test(job_id: str, right_query: str, by_whom: str) -> int`, checked by the same guardrails as `confirm`
- `POST /dev/requests/{job_id}/again`, `POST /dev/requests/{job_id}/test`

"Ask again" is not offered for a template, a running request, or a question in which a value was hidden (`***`), because it would ask something else. The new request's reason is "asked again by <name>, from <old job number>". Its page says "waiting to start" until it exists.

- [ ] **Step 1: Failing tests**

```python
def test_ask_again_runs_as_the_same_agent_and_says_who(developer)   # work.run_one(), then audit_log why
def test_asking_twice_queues_once(developer)
def test_a_question_with_a_hidden_value_cannot_be_asked_again(developer)
def test_a_developer_never_sees_the_rows_of_a_repeat(developer, private_values)
def test_a_right_query_joins_the_test_questions(developer)
def test_a_right_query_that_breaks_a_guardrail_is_refused(developer)  # DELETE FROM dbo.TRADES
```

- [ ] **Step 2:** `TEST tests/test_m24_actions.py`. Expected: FAIL.
- [ ] **Step 3:** Implement; the loop starts in `api.lifespan`.
- [ ] **Step 4:** `TEST tests/test_m24_actions.py tests/test_m7_explainer_labels_feedback.py`. Expected: PASS.
- [ ] **Step 5:** Commit "Ask again and add to the test questions".

### Task 7: The Agents page

**Files:** Create `templates/dev_agents.html`, `templates/dev_agent.html`. Modify `safe_query/records.py`, `dashboard/words.py`, `dashboard/dev.py`. Test `tests/test_m25_dev_pages.py`.

**Interfaces, produces:**
- `records.agent_stats(days: int = 7) -> list[dict]`: `agent, calls, failures, avg_s, input_tokens, output_tokens`
- `records.worst(agent: str, limit: int = 10) -> list[dict]`: calls whose outcome is not `ok`, and requests where that agent's step said no
- `words.AGENT_JOBS: dict[str, tuple[str, str]]`: key → (name, one-sentence job). Tasks 16 to 18 each add their new agent here
- `GET /dev/agents` (name, job, instructions version, calls, failures, average time, tokens, live grade shown as "not graded yet"), `GET /dev/agents/{agent}` (full instructions, worst recent cases)

- [ ] **Step 1: Failing tests**

```python
def test_each_agent_has_its_job_version_and_counts(developer)   # context_finder, query_writer, query_checker,
    # result_checker, explainer, label_helper, ops_helper
def test_an_agents_instructions_can_be_read(developer)
def test_an_agent_that_does_not_exist_says_so(developer)        # /dev/agents/_shared -> not found page
```

- [ ] **Step 2:** `TEST tests/test_m25_dev_pages.py`. Expected: FAIL.
- [ ] **Step 3:** Implement; only names found in `AGENT_JOBS` are opened.
- [ ] **Step 4:** `TEST tests/test_m25_dev_pages.py`. Expected: PASS.
- [ ] **Step 5:** Commit "Add the Agents page".

### Task 8: The Quality page

**Files:** Create `dashboard/charts.py`, `templates/dev_quality.html`. Modify `dashboard/dev.py`, `safe_query/work.py`. Test `tests/test_m25_dev_pages.py`.

**Interfaces:**
- Consumes `evals.runs`, `evals.cases`, `work.add`
- Produces `charts.trend_svg(values: list[float | None], label: str) -> str`: one `<svg role="img">` with a polyline, a gap where a value is None, and an `aria-label` giving the label with the first and last value
- `GET /dev/quality` (runs with a trend line, the latest run's wrong cases with links to their requests), `POST /dev/quality/run`
- `work.HANDLERS["test_run"]` calls `evals.run(evals.sample_reference, asked_by=...)`

- [ ] **Step 1: Failing tests**

```python
def test_before_any_run_the_page_says_so()              # template rendered with no runs: "No test run yet"
def test_past_runs_and_wrong_cases_are_listed(developer)
def test_the_run_button_queues_one_run_only(developer)
def test_a_queued_run_saves_its_result(monkeypatch)      # evals.run replaced; handler passes asked_by
def test_a_trend_line_has_a_gap_and_a_label()
```

- [ ] **Step 2:** `TEST tests/test_m25_dev_pages.py`. Expected: FAIL.
- [ ] **Step 3:** Implement. The button reads "Running" while a run is queued or running.
- [ ] **Step 4:** `TEST tests/test_m25_dev_pages.py`. Expected: PASS.
- [ ] **Step 5:** Commit "Add the Quality page".

### Task 9: The Health page

**Files:** Create `templates/dev_health.html`. Modify `dashboard/data.py`, `dashboard/dev.py`. Test `tests/test_m25_dev_pages.py`.

**Interfaces:**
- Consumes `health.latest`, `charts.trend_svg`
- Produces `data.failures_by_reason(days: int = 14) -> list[{"code", "words", "count"}]`, `data.slowest_steps(days: int = 14) -> list[{"name", "average_s", "longest_s", "count"}]`, `data.daily(days: int = 14) -> {"days", "answered", "failed", "median_s"}`
- `GET /dev/health`

Each reason links to `/dev/requests?reason=<code>`.

- [ ] **Step 1: Failing tests**

```python
def test_a_down_part_shows_its_error(developer)
def test_failures_are_counted_by_reason_and_link_to_the_requests(developer)
def test_the_slowest_step_comes_first()
def test_a_day_with_no_requests_is_a_gap_not_an_error()
```

- [ ] **Step 2 to 4:** `TEST tests/test_m25_dev_pages.py`: FAIL, implement, PASS.
- [ ] **Step 5:** Commit "Add the Health page".

### Task 10: The Connect page

**Files:** Create `templates/dev_connect.html`. Modify `dashboard/dev.py`, `templates/how.html`, `dashboard/__init__.py` (`how_page`), `dashboard/static/live.js`, `tests/test_m16_screens.py`.

**Interfaces, produces:** `GET /dev/connect`: the connection steps, the example agent from `app/examples/team_agent.py` with a "Copy" button, the link to `FRONT_DOOR_URL/docs`, the reason codes, the query templates, the link to the try page (when it is on) and to the AI records and traces tools (when set). The developer part leaves `how.html`.

- [ ] **Step 1:** Move `test_developers_get_links_and_reason_codes` to `/dev/connect`, and add `test_how_it_works_has_no_developer_part(manager)`.
- [ ] **Step 2:** `TEST tests/test_m16_screens.py`. Expected: FAIL.
- [ ] **Step 3:** Implement. "Copy" uses `navigator.clipboard` in `live.js`.
- [ ] **Step 4:** `TEST tests/test_m16_screens.py tests/test_m17_teams.py`. Expected: PASS.
- [ ] **Step 5:** Commit "Add the Connect page".

**Stage 2 ends here.** Open every developer page in the browser as `dev.developer`, show the user, and wait for their go-ahead.

---

# Stage 3: Simple view

Job numbers, reason codes and query text do not appear as words on Home, Activity or the simple request page. The approval, wrong-answer and label pages keep what a decider needs.

### Task 11: Home

**Files:** Create `dashboard/home.py`, `templates/home.html`. Modify `dashboard/__init__.py`, `dashboard/words.py`, `templates/base.html`, `tests/test_m10_dashboard.py`, `tests/test_m16_screens.py`. Delete `templates/overview.html`. Test `tests/test_m26_simple_view.py`.

**Interfaces:**
- Consumes `health.summary`, `evals.runs`, `data.needs_you`, `charts.trend_svg`
- Produces `home.headline() -> {"ok", "sentence"}` (everything stopped, with who and why, beats a health problem), `home.today() -> {"answered", "refused", "failed", "hidden"}`, `home.trend(days: int = 14) -> {"answered": list, "quality": list, "latest": str | None}`, `home.recent(limit: int = 8) -> list[{"sentence", "when", "job_id"}]`
- `words.activity(who: str, question: str, status: str, hidden: bool) -> str`, a fixed rule with no model call: `"<who> asked: “<question>”. Answered."`, `"… Answered, private values hidden."`, `"… Refused, to keep data safe."`, `"… Could not be done."`, `"… Stopped."`, `"… Waiting for approval."`, `"… Asked back for more detail."`, `"… Still working."`. A question over 120 characters is cut with "…".
- `GET /` is Home. A person in `DEVELOPER_GROUPS` with no chosen view goes to `/dev/requests` (303).
- Test-question runs (reason starting "evaluation:") are left out of Home and Activity, so they do not look like real use.

Home shows, in order: the headline with "Stop everything" or "Resume" for those who may; "Needs you" with a "Look" link each; today; the two trend lines with "39 of 41 test questions"; what happened just now, each with "Why?". It refreshes every 15 seconds.

- [ ] **Step 1: Failing tests**

```python
def test_home_says_all_is_well_or_what_is_wrong(manager)
def test_home_counts_today_and_hidden_answers(manager)
def test_activity_is_a_sentence_without_codes_or_job_numbers(manager)   # no "q-" text, no "TOO_BIG", no "SELECT"
def test_a_long_or_odd_question_is_cut_and_shown_as_text(manager)       # "<script>x</script>" + 500 chars
def test_home_loads_when_the_model_is_down(monkeypatch)                 # agents.model raises
def test_a_developer_starts_in_the_developer_view(developer)
def test_test_question_runs_are_not_counted_as_real_use(manager)
```

- [ ] **Step 2:** `TEST tests/test_m26_simple_view.py`. Expected: FAIL.
- [ ] **Step 3:** Implement. Update the old tests that read the overview table from `/`: `tom.techlead` and `dev.developer` first open `/view/simple`. Long queries appear under "Needs you" for those who may stop them.
- [ ] **Step 4:** `TEST tests/test_m26_simple_view.py tests/test_m10_dashboard.py tests/test_m16_screens.py tests/test_m18_try.py`. Expected: PASS.
- [ ] **Step 5:** Commit "Make Home a plain summary".

### Task 12: Activity and the plain request page

**Files:** Create `templates/activity.html`. Modify `dashboard/home.py`, `dashboard/__init__.py`, `templates/job.html`, `templates/base.html`, `tests/test_m10_dashboard.py`, `tests/test_m16_screens.py`.

**Interfaces, produces:**
- `home.activity(days: int = 14, page_no: int = 1) -> {"rows": list, "pages": int}`
- `GET /activity`; the menu becomes Home, Needs you, Activity, Settings (and "How it works", "Try it" at the side)
- `/jobs/{job_id}` shows: the story, the status in words, stop, continue, "this answer is wrong", the test answer on the try page's own requests, and "Full detail" for developers. Steps, query, codes and tables are gone from it.

- [ ] **Step 1: Failing tests**

```python
def test_activity_lists_two_weeks_in_sentences(manager)
def test_the_request_page_tells_the_story_and_hides_the_machinery(manager)  # no "SELECT", no "dbo.", story id present
def test_the_menu_is_home_needs_you_activity_settings(manager)
```

- [ ] **Step 2:** `TEST tests/test_m26_simple_view.py`. Expected: FAIL.
- [ ] **Step 3:** Implement. Move the old step, plain-words and AI-records assertions to `/dev/requests/{job_id}` signed in as `dev.developer`. The mail links keep working.
- [ ] **Step 4:** `TEST tests/test_m26_simple_view.py tests/test_m10_dashboard.py tests/test_m16_screens.py tests/test_m18_try.py tests/test_m9_monitor.py`. Expected: PASS.
- [ ] **Step 5:** Commit "Add Activity and a plain request page".

**Stage 3 ends here.** Run `.\check.ps1`, open Home, Activity and a request in the browser as `mia.manager`, show the user, and wait for their go-ahead.

---

# Stage 4: Prove look-ups

### Task 13: The look-up tools

**Files:** Create `safe_query/lookups.py`. Test `tests/test_m27_lookups.py`.

**Interfaces, produces:**
- `lookups.search_tables(agent: str, source: str, words: str) -> list[{"table", "purpose"}]`, at most 8, closest by meaning
- `lookups.describe_table(agent, source, table: str) -> {"table", "purpose", "one_row_is", "columns": [{"name", "type", "meaning", "private"}], "joins"}`
- `lookups.count_column(agent, source, table: str, column: str) -> {"rows", "different_values", "empty"}`
- `lookups.tools_for(agent: str, source: str, job_id: str) -> list[StructuredTool]` named as above; a refusal comes back to the model as `{"error": <reason words>}`; every result is wrapped with `agents.information`

Only tables of the asker's role. `count_column` uses the existing `profile_stats` query through `templates._Run`, so guardrails, audit, stops and the "Can read data" switch apply, and it returns the three counts only.

- [ ] **Step 1: Failing tests, including the attacks**

```python
def test_search_shows_only_tables_of_the_role()          # desks-only-agent never sees CLIENTS
def test_describe_refuses_a_table_outside_the_role()     # TABLE_NOT_ALLOWED
def test_a_count_returns_counts_and_never_values(private_values)   # keys == {"rows","different_values","empty"}
def test_a_table_name_that_is_really_a_command_is_refused()        # "dbo.TRADES; DROP TABLE dbo.DESKS"
def test_counting_respects_the_read_data_switch()
def test_a_meaning_that_gives_orders_is_wrapped_as_information()
```

- [ ] **Step 2 to 4:** `TEST tests/test_m27_lookups.py`: FAIL, implement, PASS.
- [ ] **Step 5:** Commit "Add read-only look-up tools".

### Task 14: The tool loop and the trial

**Files:** Create `safe_query/agents/instructions/context_finder_lookups.md`, `safe_query/lookup_trial.py`. Modify `safe_query/agents/__init__.py`. Test `tests/test_m27_lookups.py`.

**Interfaces, produces:**
- `agents.ask_with_tools(agent: str, answer_shape, job_id: str, tools: list, max_lookups: int = 6, parent: dict | None = None, prompt: str | None = None, **parts) -> tuple[BaseModel, str]`
- One `agent_calls` row per call of this function, tokens summed, `lookups = [{"tool", "args", "ok"}]`

Loop: `model().bind_tools(tools)`; run each tool call and answer with a `ToolMessage` carrying its `tool_call_id`; after `max_lookups` calls, further ones get "no more look-ups". Then one last call without tools, with `format=` the answer's schema, as `ask` does.

- [ ] **Step 1: Failing tests** (fake model)

```python
def test_the_agent_looks_up_then_answers(monkeypatch)
def test_look_ups_stop_at_six(monkeypatch)
def test_a_tool_that_does_not_exist_is_answered_not_crashed(monkeypatch)
def test_the_look_ups_are_recorded(monkeypatch)
```

- [ ] **Step 2 to 4:** `TEST tests/test_m27_lookups.py`: FAIL, implement, PASS.
- [ ] **Step 5:** Write `lookup_trial.py`: for every test question that lists `tables`, run the Context finder today's way and the look-up way; report tables right, unusable answers, median seconds and average look-ups for both to `/reports/lookup_trial.json`. Verdict **PASS** only if look-ups get at least as many tables right, have at most 1 unusable answer in 20, and take at most twice the median time.
- [ ] **Step 6:** Run it and commit "Try look-ups on the local model".

```powershell
docker compose run --rm tests python -m safe_query.lookup_trial
```

**Stage 4 ends here.** Give the user the numbers and the verdict, and wait. If it fails, build Task 15 anyway and leave its switch off.

---

# Stage 5: Agents

### Task 15: Upgrade switches, and look-ups in the Context finder

**Files:** Modify `safe_query/switches.py`, `safe_query/flow.py` (`context`), `dashboard/__init__.py`, `templates/settings.html`, `templates/how.html`, `SAFE_QUERY_ARCHITECTURE.md` (the "agents have no tools" rule, in every place it is said). Test `tests/test_m28_upgrades.py`.

**Interfaces, produces:**
- `switches.FEATURES = {"lookups": "Agents look things up", "planning": "Plan questions with several parts", "grading": "Grade live answers", "improving": "Suggest improvements"}`
- `switches.feature(name: str) -> bool` (off unless set), `switches.grade_one_in() -> int` (1 unless set), `switches.set_feature(who: Identity, name: str, value: str, why: str) -> None` (managers only, reason needed; stored in `settings` with agent and source `*`)
- `POST /settings/upgrades`

With `lookups` on and no tables named by the asker, `context` uses `ask_with_tools` with the lookups instructions. The tables it chooses still pass `catalog.usable`. An unusable answer falls back to today's way. The timeline shows "looked up: …".

- [ ] **Step 1: Failing tests**

```python
def test_every_upgrade_is_off_at_first()
def test_only_a_manager_switches_an_upgrade(viewer)
def test_with_the_switch_off_no_tool_is_offered(monkeypatch)
def test_a_table_outside_the_role_is_dropped_even_after_look_ups(monkeypatch)
def test_the_timeline_shows_what_was_looked_up(developer, monkeypatch)
```

- [ ] **Step 2 to 4:** `TEST tests/test_m28_upgrades.py tests/test_m6_agents.py`: FAIL, implement, PASS.
- [ ] **Step 5:** Commit "Let the Context finder look things up".

### Task 16: The Grader

**Files:** Create `safe_query/grader.py`, `agents/instructions/grader.md`, `store/schema/011_grades.sql`. Modify `agents/__init__.py`, `api.py`, `dashboard/data.py`, `dashboard/words.py`, `templates/needs_you.html`, `templates/dev_agents.html`, `templates/dev_quality.html`, `templates/settings.html`, `dashboard/__init__.py`. Test `tests/test_m28_upgrades.py`.

**Interfaces, produces:**
- `agents.Grade{answers_question: bool, summary_matches: bool | None, score: int (1-5), reason: str}`
- Tables `grades(grade_id, job_id unique, answers_question, summary_matches, score, reason, instructions, model, created_at)`, `grade_reviews(review_id, grade_id, by_whom, decision 'fine'|'reported', why, at)`
- `grader.LOW = 2`; `grader.due(limit: int = 1) -> list[dict]`; `grader.grade(job_id: str) -> dict | None`; `grader.start_loop()` every 30 seconds
- `POST /grades/{grade_id}` (`fine` or `reported`; `reported` also calls `feedback.report`)

`due` returns answered requests that finished after grading was switched on, whose reason does not start with "evaluation:", not yet graded, picked 1 in `grade_one_in()` by a hash of the job number, and nothing while any request is running. The Grader sees only `masked_result` (first 20 rows). An expired result is skipped. A low mark appears in "Needs you" for `CAN_CONFIRM_REPORTS`. The live grade shows on the Query writer and Explainer rows and as a trend on Quality. The number is set on the Settings page.

- [ ] **Step 1: Failing tests** (fake model)

```python
def test_an_answer_is_graded_once()
def test_nothing_is_graded_with_the_switch_off()
def test_test_runs_are_not_graded()
def test_the_grader_sees_only_hidden_values(monkeypatch, private_values)
def test_a_low_mark_needs_a_person(manager)
def test_it_was_wrong_becomes_a_report(developer)
def test_grading_waits_while_a_request_runs()
```

- [ ] **Step 2 to 4:** `TEST tests/test_m28_upgrades.py`: FAIL, implement, PASS.
- [ ] **Step 5:** Commit "Grade live answers".

### Task 17: Planning

**Files:** Create `safe_query/planner.py`, `agents/instructions/planner.md`. Modify `contract.py` (version `1.1.0`), `flow.py`, `service.py`, `api.py` (REST and MCP), `dashboard/try_it.py`, `dashboard/timeline.py`, `CONNECT_YOUR_AGENT.md`. Test `tests/test_m29_planner.py`.

**Interfaces, produces:**
- `AskRequest.allow_plan: bool = False`; `GovernedResult.parts: list[dict] = []` (each `question, status, reason, rows, tables_used, masked_columns`)
- `agents.Plan{parts: list[str]}`; `planner.MAX_PARTS = 3`; `planner.split(question: str, job_id: str) -> list[str]`; `planner.run(agent, req, source, job_id) -> GovernedResult`
- `flow.ask(agent, req, source, job_id, thread: str | None = None, read_only: bool = False, record: bool = True)`

Used only when the switch is on **and** `allow_plan` is true. One part or none: today's path. More than three: `need_more_info`, "Please ask at most three things at once." Each part runs all seven steps under the **same job number** with its own thread (`<job>.1`), read-only, without its own "finished" record; so stop, the monitor and the timeline see one request. A step 0 "planning" (actor "Planner") lists the parts, and the plan is shown on both request pages. All parts answered → `answered`, and the Explainer joins the part summaries (without the model, a fixed rule joins them). Otherwise the status of the first part that was not answered, with "Part 2: <reason>". `rows` stays empty; the rows are in `parts`.

- [ ] **Step 1: Failing tests** (fake Planner)

```python
def test_two_questions_are_answered_as_two_parts()
def test_without_allow_plan_nothing_changes()
def test_four_parts_are_asked_back()
def test_a_part_that_would_change_data_is_refused()
def test_a_part_outside_the_role_shows_which_part_failed()
def test_stop_between_parts_stops_the_rest()
def test_a_planned_request_counts_once_today()
```

- [ ] **Step 2 to 4:** `TEST tests/test_m29_planner.py tests/test_m5_front_door.py tests/test_m12_changes.py`: FAIL, implement, PASS.
- [ ] **Step 5:** Commit "Plan questions with several parts".

### Task 18: The Improver

**Files:** Create `safe_query/improver.py`, `agents/instructions/improver.md`, `store/schema/012_improvements.sql`. Modify `agents/__init__.py`, `work.py`, `dashboard/dev.py`, `templates/dev_quality.html`. Test `tests/test_m30_improver.py`.

**Interfaces, produces:**
- Tables `improvements(improvement_id, kind 'meaning'|'example'|'test_question'|'instructions', source, agent, detail jsonb, why, evidence jsonb, instructions, created_at)`, `improvement_decisions(decision_id, improvement_id, decision 'approved'|'turned down', by_whom, why, at)`
- `improver.gather(days: int = 7) -> dict` (failures, low grades, reports; queries redacted, no rows); `improver.run(asked_by: str) -> int` (at most 5 new, the same suggestion never twice); `improver.decide(improvement_id, by_whom, decision, why) -> None`
- `work.HANDLERS["improve"]`; when the switch is on, the work loop adds one a day
- `POST /dev/quality/suggest`, `POST /dev/quality/improvements/{improvement_id}`

On approval: `meaning` → `catalog_fixes` (the table and column must exist); `example` → `verified_examples` with origin "approved"; `test_question` → `test_questions`; the query of the last two must pass the guardrails for the evidence's agent. `instructions` → **nothing is applied**; the page shows the proposed text to copy into the reviewed release.

- [ ] **Step 1: Failing tests** (fake model)

```python
def test_suggestions_come_from_failures_and_wait_for_a_person()
def test_nothing_is_used_before_approval()
def test_an_approved_meaning_is_used()
def test_an_example_that_breaks_a_guardrail_cannot_be_approved()
def test_approving_new_instructions_changes_no_file()
def test_the_same_suggestion_is_not_made_twice()
def test_what_the_improver_reads_holds_no_rows_or_private_values(private_values)
```

- [ ] **Step 2 to 4:** `TEST tests/test_m30_improver.py`: FAIL, implement, PASS.
- [ ] **Step 5:** Commit "Suggest improvements for a person to approve".

### Task 19: Documents, full check, company copy

**Files:** `SAFE_QUERY_ARCHITECTURE.md`, `SAFE_QUERY_FOR_MANAGER.md`, `BUILD_PROGRESS.md`, `docs/`, the company copy folder.

- [ ] **Step 1:** Architecture: the two views, what is recorded and for how long, health, the four upgrades and their switches. No tool names. Decisions table rows for each ruling.
- [ ] **Step 2:** Manager document: the new menus and the concepts now applied.
- [ ] **Step 3:** Run `.\check.ps1`. Expected: every test passes and the score is at least 9 in 10. Then run the test questions again with look-ups on (if the trial passed) and note both scores.
- [ ] **Step 4:** Rebuild the Word and PDF copies with the `safe-query-docs` image.
- [ ] **Step 5:** Refresh the company copy as before: names removed, its own `COMPANY_SETUP.md` updated, no `.env` or `secrets/*.env`, then search it for forbidden names.
- [ ] **Step 6:** Commit, then use `superpowers:finishing-a-development-branch`.

## Choices made in this plan

| Choice | Why | Cost if wrong |
| --- | --- | --- |
| The pass mark for the look-up trial (Task 14) | The design asks for a yes or no and gives no mark | Move the mark; the numbers are shown anyway |
| All four switches are off at first | So nothing changes until you turn it on | Turn them on in Settings |
| The new agent that splits a question is called the Planner | The design names the upgrade, not the agent | Rename |
| Developers land in the developer view | It follows the sign-in group | One click to "Simple view" |
| "Try it" stays visible in the simple view when switched on | Your manager and tech lead were to use it there | Remove the link |
| "Ask again" is not offered when a value was hidden | It would ask a different question | Type it on the try page |

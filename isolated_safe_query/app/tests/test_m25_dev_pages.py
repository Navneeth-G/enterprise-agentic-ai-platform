"""The developer pages: Agents, Quality and Health (SAFE_QUERY_REDESIGN_PLAN.md, tasks 7 to 9)."""
import datetime as dt
import html
import types
import uuid

import pytest

from conftest import pg_admin
from safe_query import agents, audit, evals, records, runner, store, work
from safe_query.dashboard import charts, data, templates, words
from safe_query.reasons import describe
from test_m10_dashboard import DASH, csrf
from test_m16_screens import developer  # noqa: F401  (a fixture)
from test_m20_history import report

SEVEN = ("context_finder", "query_writer", "query_checker", "result_checker", "explainer", "label_helper",
         "ops_helper")


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def text_of(client, path: str) -> str:
    r = client.get(f"{DASH}{path}")
    assert r.status_code == 200, (path, r.status_code)
    return html.unescape(r.text)


# --- task 7: the Agents page ---------------------------------------------------------------------
def test_each_agent_has_its_job_version_and_counts(developer):
    assert tuple(words.AGENT_JOBS) == SEVEN
    before = {s["agent"]: s for s in records.agent_stats()}.get("ops_helper", {"calls": 0, "failures": 0})
    job = runner.new_job_id()
    records.save_call(job, "ops_helper", "1", "test-model", now(), 1500, 30, 12, "unusable", {}, {"answer": "?"})
    after = {s["agent"]: s for s in records.agent_stats()}["ops_helper"]
    assert after["calls"] == before["calls"] + 1 and after["failures"] == before["failures"] + 1
    assert after["avg_s"] > 0 and after["input_tokens"] >= 30 and after["output_tokens"] >= 12
    page = text_of(developer, "/dev/agents")
    for key in SEVEN:
        name, job_text = words.AGENT_JOBS[key]
        assert name in page and job_text in page and f'href="/dev/agents/{key}"' in page
        assert f"v{agents.instructions(key)[0]}" in page
    assert "not graded yet" in page


def test_an_agents_instructions_can_be_read(developer):
    job = runner.new_job_id()
    reason = f"no {uuid.uuid4().hex[:8]}"
    records.save_call(job, "query_checker", "2", "test-model", now(), 10, 1, 1, "unusable", {}, {"answer": reason})
    assert records.worst("query_checker")[0]["job_id"] == job
    page = text_of(developer, "/dev/agents/query_checker")
    first_line = agents.instructions("query_checker")[1].splitlines()[0]
    assert first_line in page and words.AGENT_JOBS["query_checker"][1] in page and job in page


def test_an_agent_that_does_not_exist_says_so(developer):
    for name in ("_shared", "nobody"):
        r = developer.get(f"{DASH}/dev/agents/{name}")
        assert r.status_code == 403 and "no agent with that name" in r.text


# --- task 8: the Quality page --------------------------------------------------------------------
@pytest.fixture
def pretend_runs():
    """Made-up test runs, removed afterwards: they would otherwise show as the latest score."""
    yield
    with pg_admin() as conn:
        conn.execute("DELETE FROM safe_query.test_run_cases WHERE run_id IN "
                     "(SELECT run_id FROM safe_query.test_runs WHERE asked_by LIKE 'test-%')")
        conn.execute("DELETE FROM safe_query.test_runs WHERE asked_by LIKE 'test-%'")


@pytest.fixture
def held_runs():
    """A run queued here is born already started, so the front door never runs the whole set for it."""
    with pg_admin() as conn:
        conn.execute("CREATE OR REPLACE FUNCTION safe_query.test_hold_run() RETURNS trigger LANGUAGE plpgsql "
                     "AS $$ BEGIN NEW.started_at := now(); RETURN NEW; END $$")
        conn.execute("CREATE TRIGGER test_hold_run BEFORE INSERT ON safe_query.work_requests FOR EACH ROW "
                     "WHEN (NEW.kind = 'test_run') EXECUTE FUNCTION safe_query.test_hold_run()")
    try:
        yield
    finally:
        with pg_admin() as conn:
            conn.execute("UPDATE safe_query.work_requests SET finished_at = now() "
                         "WHERE kind = 'test_run' AND finished_at IS NULL")
            conn.execute("DROP TRIGGER test_hold_run ON safe_query.work_requests")
            conn.execute("DROP FUNCTION safe_query.test_hold_run()")


def test_before_any_run_the_page_says_so():
    page = templates.env.get_template("dev_quality.html").render(
        rows=[], wrong=[], latest=None, running=False, trend="", me=None, csrf=None,
        request=types.SimpleNamespace(query_params={}))
    assert "No test run yet" in page


def test_past_runs_and_wrong_cases_are_listed(developer, pretend_runs):
    who = f"test-{uuid.uuid4().hex[:8]}"
    evals.save_run(report(), now(), who)
    page = text_of(developer, "/dev/quality")
    assert who in page and "1 of 2" in page and "<svg" in page
    assert "r7" in page and "TOO_BIG" in page and 'href="/dev/requests/q-test"' in page


def test_the_run_button_queues_one_run_only(developer, held_runs):
    token = csrf(developer, "/dev/quality")
    for _ in range(2):
        assert developer.post(f"{DASH}/dev/quality/run", data={"csrf": token}).status_code == 303
    queued = store.query("SELECT asked_by FROM work_requests WHERE kind = 'test_run' AND finished_at IS NULL")
    assert [r["asked_by"] for r in queued] == ["dev.developer"]
    assert "Running" in text_of(developer, "/dev/quality")


def test_a_queued_run_saves_its_result(monkeypatch, pretend_runs):
    asked = {}

    def fake_run(reference_runner, only=None, asked_by="command line"):
        asked.update(reference=reference_runner, asked_by=asked_by)
        evals.save_run(report(), now(), asked_by)

    monkeypatch.setattr(evals, "run", fake_run)
    who = f"test-{uuid.uuid4().hex[:8]}"
    work.HANDLERS["test_run"]({"kind": "test_run", "asked_by": who, "detail": {}, "job_id": None})
    assert asked == {"reference": evals.sample_reference, "asked_by": who}
    assert evals.runs(1)[0]["asked_by"] == who


def test_a_trend_line_has_a_gap_and_a_label():
    svg = charts.trend_svg([50, 75, None, 100, 90], "Right answers, %")
    assert svg.startswith('<svg role="img"') and svg.count("<polyline") == 2
    assert 'aria-label="Right answers, %: first 50, last 90"' in svg
    assert 'aria-label="Nothing: no values yet"' in charts.trend_svg([None], "Nothing")


# --- task 9: the Health page ---------------------------------------------------------------------
def test_a_down_part_shows_its_error(developer):
    part = f"test part {uuid.uuid4().hex[:6]}"
    store.execute("INSERT INTO part_state (part, up, detail, checked_at, since) "
                  "VALUES (%s, false, 'ConnectionError: the test says no', now(), now())", (part,))
    try:
        page = text_of(developer, "/dev/health")
        assert part in page and "ConnectionError: the test says no" in page and "not reachable" in page
    finally:
        with pg_admin() as conn:
            conn.execute("DELETE FROM safe_query.part_state WHERE part = %s", (part,))


def counted(code: str) -> int:
    return {f["code"]: f["count"] for f in data.failures_by_reason()}.get(code, 0)


def test_failures_are_counted_by_reason_and_link_to_the_requests(developer):
    before, job = counted("TOO_BIG"), runner.new_job_id()
    store.execute("INSERT INTO query_jobs (job_id, agent, status) VALUES (%s, 'kb-agent', 'refused')", (job,))
    audit.record(job, "finished", agent="kb-agent", status="refused", reason_code="TOO_BIG")
    assert counted("TOO_BIG") == before + 1
    assert {"code": "TOO_BIG", "words": describe("TOO_BIG"), "count": before + 1} in data.failures_by_reason()
    assert 'href="/dev/requests?reason=TOO_BIG"' in text_of(developer, "/dev/health")


def test_the_slowest_step_comes_first():
    # dated long ago: the records are append-only, so the made-up step stays out of the last 14 days
    started = now() - dt.timedelta(days=400)
    audit.step(runner.new_job_id(), 9, "test slow step", "fixed rule", started, "yes")
    with pg_admin() as conn:
        conn.execute("INSERT INTO safe_query.step_events (job_id, step, step_name, actor, started_at, ended_at) "
                     "VALUES (%s, 9, 'test very slow step', 'fixed rule', %s, %s)",
                     (runner.new_job_id(), started, started + dt.timedelta(seconds=10**9)))
    steps = data.slowest_steps(days=500)
    assert steps[0]["name"] == "test very slow step"
    assert steps[0]["average_s"] == steps[0]["longest_s"] == 10**9 and steps[0]["count"] >= 1
    assert [s["average_s"] for s in steps] == sorted((s["average_s"] for s in steps), reverse=True)
    assert "test very slow step" not in [s["name"] for s in data.slowest_steps()]


def test_a_day_with_no_requests_is_a_gap_not_an_error():
    seen = data.daily(days=400)
    assert len(seen["days"]) == len(seen["answered"]) == len(seen["failed"]) == len(seen["median_s"]) == 400
    assert seen["answered"][0] is None and seen["failed"][0] is None and seen["median_s"][0] is None
    assert seen["answered"][-1] is not None
    assert charts.trend_svg(seen["median_s"], "Median seconds").startswith("<svg")


def test_each_trend_line_says_its_numbers(developer):
    page = text_of(developer, "/dev/health")
    assert page.count("latest ") >= 3 and page.count("highest ") >= 3

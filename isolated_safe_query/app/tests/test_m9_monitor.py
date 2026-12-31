"""Milestone 9: the Query Monitor, mail, Stop this request, Stop everything, and the Ops helper.

Done when: a slow test query sends one mail and can be stopped, Stop everything stops all
requests until Resume, and the Ops helper explains a failure.
"""
import contextlib
import json
import threading
import time

import httpx
import pytest

from conftest import assert_nothing_private
from safe_query import access, agents, connectors, controls, limits, monitor, ops_helper, runner, service, store
from safe_query.contract import AskRequest
from safe_query.reasons import Refused
from safe_query.signin import Identity

SOURCE = "sqlserver_trades"
WHY = "testing the Query Monitor"
MAILBOX = "http://test-mail:8025"
TEST_AGENT = Identity("agent", "test-agent")
KB = Identity("agent", "knowledge-base-agent")
MANAGER = Identity("person", "mia.manager", ("managers",), "mia.manager@example.com")
TECH_LEAD = Identity("person", "tom.techlead", ("tech-leads",), "tom.techlead@example.com")
DEVELOPER = Identity("person", "dev.developer", ("developers",), "dev.developer@example.com")
VIEWER = Identity("person", "vic.viewer", ("viewers",), "vic.viewer@example.com")


def wait_until(check, timeout=30.0, every=0.5):
    end = time.time() + timeout
    while time.time() < end:
        value = check()
        if value:
            return value
        time.sleep(every)
    raise AssertionError("waited too long")


@contextlib.contextmanager
def setting(agent, name, value):
    limits.set_limit(agent, SOURCE, name, value, "tests@example.com", "milestone 9 test")
    try:
        yield
    finally:
        limits.set_limit(agent, SOURCE, name, float(limits.defaults()[name]), "tests@example.com", "back to default")


def mails_about(job_id):
    r = httpx.get(f"{MAILBOX}/api/v1/search", params={"query": job_id}, timeout=10)
    r.raise_for_status()
    return r.json()["messages"]


def start_slow(seconds=60, agent="limits-test-agent"):
    """A made-up slow query, watched by the Query Monitor like any other."""
    delay = f"WAITFOR DELAY '00:{seconds // 60:02d}:{seconds % 60:02d}'"
    job_id = runner.new_job_id()
    store.execute("INSERT INTO query_jobs (job_id, agent, source, status, why, query, worker, heartbeat_at) "
                  "VALUES (%s, %s, %s, 'running', %s, %s, %s, now())",
                  (job_id, agent, SOURCE, "made-up slow test query", delay, monitor.WORKER))
    rq = connectors.get(SOURCE).start(delay, 1, 300)
    t = threading.Thread(target=monitor.watch, args=(job_id, rq, agent, SOURCE), daemon=True)
    t.start()
    return job_id, rq, t


def end_job(job_id):
    store.execute("UPDATE query_jobs SET status = 'stopped' WHERE job_id = %s AND status = 'running'", (job_id,))


# --- background jobs --------------------------------------------------------------------------------
def test_a_request_that_takes_long_becomes_a_background_job():
    with setting("test-agent", "quick_wait_s", 0.5):
        out = service.ask(TEST_AGENT, AskRequest(question="How many trades did each desk make in 2025?", why=WHY,
                                                 source=SOURCE))
    assert out.status == "running" and out.job_id and "job number" in out.reason
    assert service.get(TEST_AGENT, out.job_id).status == "running"
    wait_until(lambda: service.check(TEST_AGENT, out.job_id).status != "running", timeout=300)
    got = service.get(TEST_AGENT, out.job_id)
    assert got.status == "answered" and len(got.rows) == 4
    assert service.check(KB, out.job_id).reason_code == "UNKNOWN_JOB"  # only the asker sees its job


def test_a_quick_request_is_answered_at_once():
    out = service.ask(KB, AskRequest(template="list_objects", why=WHY, source=SOURCE))
    assert out.status == "answered"
    row = store.one("SELECT status, why, worker FROM query_jobs WHERE job_id = %s", (out.job_id,))
    assert row["status"] == "answered" and row["why"] == WHY and row["worker"] == monitor.WORKER


# --- one mail, and Stop this request -----------------------------------------------------------------
def test_a_slow_query_sends_one_mail_and_can_be_stopped(private_values):
    with setting("limits-test-agent", "long_query_mail_s", 1):
        job_id, rq, t = start_slow()
        try:
            time.sleep(2)
            monitor.check_once()
            monitor.check_once()  # a second look sends no second mail
            found = wait_until(lambda: mails_about(job_id))
            time.sleep(1)
            monitor.check_once()
            assert len(mails_about(job_id)) == 1
            mail = httpx.get(f"{MAILBOX}/api/v1/message/{found[0]['ID']}", timeout=10).json()
            assert [a["Address"] for a in mail["To"]] == [access.responsible_person("limits-test-agent")]
            text = mail["Text"]
            for part in ("made-up slow test query", "WAITFOR", "running for", f"/jobs/{job_id}?action=continue",
                         f"/jobs/{job_id}?action=stop", "no reply means it carries on"):
                assert part in text
            assert_nothing_private([[text]], private_values)
            assert rq.is_running()

            started = time.time()
            controls.stop_request(DEVELOPER, job_id, "testing the stop button")
            t.join(10)
            assert rq.state == "stopped" and rq.failure.kind == "STOPPED" and time.time() - started < 5
            job = store.one("SELECT stopped_by, stop_reason FROM query_jobs WHERE job_id = %s", (job_id,))
            assert job == {"stopped_by": "dev.developer@example.com", "stop_reason": "testing the stop button"}
            events = [r["event"] for r in store.query("SELECT event FROM audit_log WHERE job_id = %s "
                                                       "ORDER BY audit_id", (job_id,))]
            assert events.count("long query mail") == 1 and "stop" in events
        finally:
            rq.stop()
            end_job(job_id)


def test_a_stop_from_anywhere_is_real():
    """Only a stop record, written by another program such as the dashboard: the query still stops."""
    job_id, rq, t = start_slow()
    try:
        time.sleep(1)
        store.execute("INSERT INTO stop_events (scope, job_id, action, who, why) "
                      "VALUES ('request', %s, 'stop', 'olga.owner@example.com', 'from another program')", (job_id,))
        t.join(10)
        assert rq.state == "stopped" and rq.failure.kind == "STOPPED"
    finally:
        rq.stop()
        end_job(job_id)


def test_the_time_limit_and_continue():
    with setting("limits-test-agent", "time_limit_s", 2):
        job_id, rq, t = start_slow(seconds=30)
        t.join(20)
        assert rq.state == "stopped" and rq.failure.kind == "TIME_LIMIT"
        assert 1.5 < rq.ended_at - rq.started_at < 6
        end_job(job_id)

        job_id, rq, t = start_slow(seconds=30)
        assert controls.continue_request(DEVELOPER, job_id, "needed for the month end") == 1
        t.join(20)
        assert rq.state == "stopped" and rq.failure.kind == "TIME_LIMIT"
        assert rq.ended_at - rq.started_at > 3.5  # one more period
        end_job(job_id)


def test_only_signed_in_team_members_can_stop_or_continue():
    job_id, rq, t = start_slow()
    try:
        for who in (VIEWER, KB):
            with pytest.raises(Refused) as no:
                controls.stop_request(who, job_id, "not allowed")
            assert no.value.code == "NOT_ALLOWED"
            with pytest.raises(Refused):
                controls.continue_request(who, job_id, "not allowed")
        with pytest.raises(Refused) as no:
            controls.stop_request(DEVELOPER, job_id, "")
        assert no.value.code == "REASON_NEEDED"
        assert rq.is_running()
    finally:
        rq.stop()
        end_job(job_id)


# --- Stop everything and Resume -----------------------------------------------------------------------
def test_stop_everything_stops_all_requests_until_resume():
    job_id, rq, t = start_slow()
    try:
        for who in (DEVELOPER, VIEWER, KB):
            with pytest.raises(Refused) as no:
                controls.stop_everything(who, "not allowed")
            assert no.value.code == "NOT_ALLOWED"
        controls.stop_everything(MANAGER, "testing stop everything")
        t.join(10)
        assert rq.state == "stopped" and rq.failure.kind == "STOPPED"  # the running one stops

        out = service.ask(KB, AskRequest(template="list_objects", why=WHY, source=SOURCE))
        assert out.status == "stopped" and out.reason_code == "STOPPED" and "testing stop everything" in out.reason
        q = service.ask(TEST_AGENT, AskRequest(question="How many desks are there?", why=WHY, source=SOURCE))
        assert q.status == "stopped"
        with pytest.raises(Refused):
            controls.resume(VIEWER, "not allowed")
    finally:
        rq.stop()
        end_job(job_id)
        controls.resume(TECH_LEAD, "test finished")
    assert service.ask(KB, AskRequest(template="list_objects", why=WHY, source=SOURCE)).status == "answered"
    who = [(r["event"], r["responsible"]) for r in store.query(
        "SELECT event, responsible FROM audit_log WHERE job_id = 'everything' ORDER BY audit_id DESC LIMIT 2")]
    assert who == [("resume", "tom.techlead@example.com"), ("stop everything", "mia.manager@example.com")]


# --- the Ops helper -------------------------------------------------------------------------------------
def test_the_ops_helper_explains_a_failure(monkeypatch, private_values):
    agents.model.cache_clear()
    monkeypatch.setenv("OLLAMA_URL", "http://nowhere.invalid:11434")
    try:
        out = service.ask(TEST_AGENT, AskRequest(question="Show the names and emails of 3 clients.", why=WHY,
                                                 source=SOURCE))
    finally:
        monkeypatch.undo()
        agents.model.cache_clear()
    assert out.status == "failed" and out.reason_code == "MODEL_UNAVAILABLE"

    records = ops_helper.records_of(out.job_id)
    assert records["outcome"]["status"] == "failed"
    assert_nothing_private([[json.dumps(records, default=str)]], private_values)
    text = ops_helper.explain(out.job_id)
    assert text and len(text) > 20
    assert "model" in text.lower() or "ai" in text.lower()
    assert ops_helper.latest(out.job_id) == text
    with pytest.raises(Exception):
        store.execute("UPDATE ops_explanations SET explanation = 'changed' WHERE job_id = %s", (out.job_id,))


# --- a restart ------------------------------------------------------------------------------------------
def _left_behind(agent, request=None, picked_up=0):
    job_id = runner.new_job_id()
    store.execute(
        "INSERT INTO query_jobs (job_id, agent, source, status, why, request, worker, heartbeat_at, started_at, "
        "picked_up) VALUES (%s, %s, %s, 'running', %s, %s, 'a-worker-that-restarted', now() - interval '5 minutes', "
        "now() - interval '5 minutes', %s)",
        (job_id, agent, SOURCE, WHY, json.dumps(request) if request else None, picked_up))
    return job_id


def _status(job_id):
    return store.one("SELECT status FROM query_jobs WHERE job_id = %s", (job_id,))["status"]


def test_a_job_left_behind_by_a_restart_is_picked_up():
    template_job = _left_behind("knowledge-base-agent", {"template": "describe_table", "values": {"table": "dbo.DESKS"}})
    twice = _left_behind("knowledge-base-agent", {"template": "list_objects", "values": {}}, picked_up=1)
    monitor.check_once()
    wait_until(lambda: _status(template_job) != "running", timeout=60)
    got = service.get(KB, template_job)
    assert got.status == "answered" and {r["column_name"].upper() for r in got.rows} == {"DESK_CODE", "DESK_NAME"}
    assert store.one("SELECT 1 AS x FROM audit_log WHERE job_id = %s AND event = 'picked up'", (template_job,))
    wait_until(lambda: _status(twice) != "running", timeout=30)
    assert service.get(KB, twice).reason_code == "LEFT_BEHIND"


def test_a_question_goes_on_from_its_saved_steps_after_a_restart():
    from safe_query import flow

    job_id = runner.new_job_id()
    first = flow.ask("test-agent", AskRequest(question="How many desks are there?", why=WHY), SOURCE, job_id)
    assert first.status == "answered"
    store.execute("INSERT INTO query_jobs (job_id, agent, source, status, why, worker, heartbeat_at, started_at) "
                  "VALUES (%s, 'test-agent', %s, 'running', %s, 'a-worker-that-restarted', "
                  "now() - interval '5 minutes', now() - interval '5 minutes')", (job_id, SOURCE, WHY))
    monitor.check_once()
    wait_until(lambda: _status(job_id) != "running", timeout=60)
    got = service.get(TEST_AGENT, job_id)
    assert got.status == "answered" and got.rows == first.rows  # from the saved state, nothing asked again

    never_started = _left_behind("test-agent")
    monitor.check_once()
    wait_until(lambda: _status(never_started) != "running", timeout=30)
    assert service.get(TEST_AGENT, never_started).reason_code == "LEFT_BEHIND"

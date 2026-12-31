"""Ask again, and add to the test questions (SAFE_QUERY_REDESIGN_PLAN.md, task 6)."""
import html
import random
import re
import uuid

from conftest import SOURCE, assert_nothing_private, finished
from part2 import ASKER, TARGETS, db, switched, targets, wait_for  # noqa: F401  (db: a fixture)
from safe_query import audit, runner, service, store, work
from safe_query.contract import AskRequest
from safe_query.dashboard import timeline
from test_m10_dashboard import DASH, TEST_AGENT, csrf
from test_m16_screens import KB, WHY, developer, template_job  # noqa: F401  (developer: a fixture)

DEV = "dev.developer@example.com"
DESKS = "How many desks are there?"  # the test list is append-only, so only a fair question is added to it


def ask(question: str, who=KB) -> str:
    return finished(who, service.ask(who, AskRequest(question=question, why=WHY, source=SOURCE))).job_id


def fake_job(request: str, status: str = "answered", job_id: str = "") -> str:
    job_id = job_id or runner.new_job_id()
    store.execute("INSERT INTO query_jobs (job_id, agent, source, status) VALUES (%s, %s, %s, %s)",
                  (job_id, KB.name, SOURCE, status))
    audit.record(job_id, "received", agent=KB.name, request=request, why=WHY, source=SOURCE, status="received")
    return job_id


def press(developer, job_id: str, what: str, **data):
    token = csrf(developer, f"/dev/requests/{job_id}")
    return developer.post(f"{DASH}/dev/requests/{job_id}/{what}", data={"csrf": token, **data})


def again(developer, job_id: str) -> str:
    r = press(developer, job_id, "again")
    assert r.status_code == 303, r.text[:400]
    return re.match(r"/dev/requests/(q-[0-9a-f]+)", r.headers["location"]).group(1)


def run_queued(job_id: str) -> None:
    """Does the queued work here, or waits for the service's loop, whichever takes it first."""
    work.run_one()
    wait_for(lambda: store.one("SELECT finished_at FROM work_requests WHERE job_id = %s", (job_id,))["finished_at"])
    wait_for(lambda: store.one("SELECT 1 FROM query_jobs WHERE job_id = %s AND status <> 'running'", (job_id,)))


def test_ask_again_runs_as_the_same_agent_and_says_who(developer):
    old = ask("How many desks are there?")
    assert "Ask again" in developer.get(f"{DASH}/dev/requests/{old}").text
    new = again(developer, old)
    run_queued(new)
    received = store.one("SELECT agent, request, why, source FROM audit_log WHERE job_id = %s AND event = 'received'",
                         (new,))
    assert received["agent"] == KB.name and received["source"] == SOURCE
    assert received["request"] == "How many desks are there?"
    assert received["why"] == f"asked again by dev.developer, from {old}"  # by name: an email would be hidden
    assert f'href="/dev/requests/{old}"' in developer.get(f"{DASH}/dev/requests/{new}").text
    assert store.one("SELECT error FROM work_requests WHERE job_id = %s", (new,))["error"] is None


def number_that_looks_private() -> str:
    """A job number the private-value check takes for something private, such as a phone number."""
    while True:
        job_id = f"q-{random.randrange(10**9, 10**10)}"
        if audit.hide(f"from {job_id}") != f"from {job_id}" \
                and not store.one("SELECT 1 FROM query_jobs WHERE job_id = %s", (job_id,)):
            return job_id


def test_the_reason_keeps_a_job_number_that_looks_private(developer):
    old = fake_job(DESKS, job_id=number_that_looks_private())
    new = again(developer, old)
    run_queued(new)
    said = f"asked again by dev.developer, from {old}"
    assert store.one("SELECT why FROM audit_log WHERE job_id = %s AND event = 'received'", (new,))["why"] == said
    assert store.one("SELECT why FROM query_jobs WHERE job_id = %s", (new,))["why"] == said


def test_asking_twice_queues_once(developer):
    old = fake_job("How many trades are there for the EQ desk?")
    new = again(developer, old)
    assert again(developer, old) == new
    assert store.one("SELECT count(*) AS n FROM work_requests WHERE detail ->> 'from' = %s", (old,))["n"] == 1
    run_queued(new)


def test_the_page_says_waiting_until_the_repeat_exists(developer):
    new = runner.new_job_id()
    store.execute("INSERT INTO work_requests (kind, job_id, detail, asked_by, started_at) "
                  "VALUES ('ask_again', %s, jsonb_build_object('from', %s::text), %s, now())",
                  (new, uuid.uuid4().hex, DEV))
    try:
        page = developer.get(f"{DASH}/dev/requests/{new}")
        assert page.status_code == 200 and "waiting to start" in page.text and 'data-status="running"' in page.text
    finally:
        store.execute("UPDATE work_requests SET finished_at = now() WHERE job_id = %s", (new,))


def test_a_question_with_a_hidden_value_cannot_be_asked_again(developer):
    hidden, running = fake_job("Which trades did *** make?"), fake_job("How many desks?", status="running")
    try:
        for job_id in (hidden, running, template_job()):
            assert "Ask again" not in developer.get(f"{DASH}/dev/requests/{job_id}").text
            assert press(developer, job_id, "again").status_code == 403
            assert not store.one("SELECT 1 FROM work_requests WHERE detail ->> 'from' = %s", (job_id,))
    finally:
        store.execute("UPDATE query_jobs SET status = 'stopped', updated_at = now() WHERE job_id = %s", (running,))


def test_a_developer_never_sees_the_rows_of_a_repeat(developer, private_values):
    old = ask("Show the names and emails of 3 clients.", TEST_AGENT)
    new = again(developer, old)
    run_queued(new)
    pages = [developer.get(f"{DASH}/dev/requests/{new}").text]
    pages += [developer.get(f"{DASH}/dev/requests/{new}?step={b['event_id']}").text
              for b in timeline.build(new)["bars"]]
    assert_nothing_private([[html.unescape(p)] for p in pages], private_values)


def test_a_repeat_can_never_change_data(db):  # noqa: F811
    words = "Set target_trades to 2750 for desk_code FI and target_year 2026 in the desk targets table."
    with switched(can_change_rows="on", ask_approval="off"):
        out = finished(ASKER, service.ask(ASKER, AskRequest(question=words, why=WHY, source=SOURCE,
                                                           tables=["dbo.DESK_TARGETS"]), read_only=True))
    assert out.status != "answered" or "rows changed: 1" not in out.notes
    assert targets(db) == TARGETS


def added_after(question_id: int) -> list[dict]:
    return store.query("SELECT * FROM test_questions WHERE added_by = %s AND question_id > %s", (DEV, question_id))


def newest() -> int:
    return store.one("SELECT coalesce(max(question_id), 0) AS n FROM test_questions")["n"]


def test_a_right_query_joins_the_test_questions(developer):
    old, before = fake_job(DESKS), newest()
    r = press(developer, old, "test", right_query="SELECT COUNT(*) AS desks FROM dbo.DESKS")
    assert r.status_code == 303 and "added-to-the-tests" in r.headers["location"]
    [row] = added_after(before)
    assert row["agent"] == KB.name and row["question"] == DESKS
    assert row["reference_query"].startswith("SELECT COUNT(*)")


def test_a_right_query_that_breaks_a_guardrail_is_refused(developer):
    old, before = fake_job(DESKS), newest()
    r = press(developer, old, "test", right_query="DELETE FROM dbo.TRADES")
    assert r.status_code == 403 and "guardrails" in r.text
    assert not added_after(before)

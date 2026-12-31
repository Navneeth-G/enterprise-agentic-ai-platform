"""Task 14: the Try it page, for the manager and tech lead to test Safe Query, then switched off."""
import re
import time
import uuid

import pytest

from conftest import SOURCE, assert_nothing_private
from safe_query import store
from safe_query.dashboard import try_it
from safe_query.reasons import Refused
from safe_query.signin import Identity
from test_m10_dashboard import DASH, csrf, manager, sign_in, viewer  # noqa: F401  (fixtures)

QUESTION = "How many trades did each desk make in 2025?"


def switch(c, on: bool):
    r = c.post(f"{DASH}/settings/try-page",
               data={"value": "on" if on else "off", "why": "a test", "csrf": csrf(c, "/settings")})
    assert r.status_code == 303, r.text


@pytest.fixture
def on(manager):
    switch(manager, True)
    yield
    switch(manager, False)


def ask(c, question: str) -> str:
    """Ask on the test page and wait until it is finished. Gives back the job number."""
    r = c.post(f"{DASH}/try", data={"question": question, "source": SOURCE, "csrf": csrf(c, "/try")})
    assert r.status_code == 303, r.text
    job_id = r.headers["location"].rsplit("/", 1)[1]
    end = time.time() + 600
    while time.time() < end:
        if c.get(f"{DASH}/api/jobs/{job_id}").json()["status"] != "running":
            return job_id
        time.sleep(2)
    raise AssertionError("the question did not finish")


def test_the_page_is_off_at_first(manager):
    assert manager.get(f"{DASH}/try").status_code == 403


def test_a_manager_asks_and_sees_the_answer(manager, on):
    job_id = ask(manager, QUESTION)
    page = manager.get(f"{DASH}/jobs/{job_id}").text
    assert '<table class="answer">' in page and "FX" in page and "Ask another" in page
    row = store.one("SELECT responsible FROM audit_log WHERE job_id = %s AND event = 'asked from test page'",
                    (job_id,))
    assert row == {"responsible": "mia.manager@example.com"}
    assert job_id in manager.get(f"{DASH}/try").text        # in the list of test questions


def test_private_values_stay_hidden(manager, on, private_values):
    job_id = ask(manager, "Show the names and emails of 3 clients.")
    page = manager.get(f"{DASH}/jobs/{job_id}").text
    table = re.search(r'<table class="answer">.*?</table>', page, re.S)
    assert_nothing_private([[table.group(0) if table else page]], private_values)


def test_viewers_cannot_use_it(viewer, on):
    assert viewer.get(f"{DASH}/try").status_code == 403


def test_switched_off_it_is_gone(manager):
    switch(manager, True)
    job_id = ask(manager, "How many desks are there?")
    switch(manager, False)
    assert manager.get(f"{DASH}/try").status_code == 403
    assert "Try it" not in manager.get(f"{DASH}/").text
    assert '<table class="answer">' not in manager.get(f"{DASH}/jobs/{job_id}").text
    r = manager.post(f"{DASH}/try", data={"question": QUESTION, "source": SOURCE, "csrf": csrf(manager, "/settings")})
    assert r.status_code == 403


def test_only_a_manager_switches_it(viewer):
    r = viewer.post(f"{DASH}/settings/try-page", data={"value": "on", "why": "viewer", "csrf": csrf(viewer, "/settings")})
    assert r.status_code == 403


def test_the_databases_are_named_in_words(manager, on):
    page = manager.get(f"{DASH}/try").text
    assert page.index('<option value="sqlserver_trades">Made-up sample trading database') < page.index(
        '<option value="oracle_trades">Made-up sample trading database (Oracle copy)')


# --- when Safe Query says no, or can't be reached --------------------------------------------------
def test_a_question_that_never_became_a_request_says_why(monkeypatch):
    stopped = {"status": "stopped", "job_id": "q-none-" + uuid.uuid4().hex[:6], "reason_code": "STOPPED",
               "reason": "Everything was stopped by mia.manager@example.com: a test"}
    monkeypatch.setattr(try_it, "_front_door", lambda *args, **kwargs: stopped)
    with pytest.raises(Refused) as no:
        try_it.ask(Identity("person", "mia.manager", ("managers",), "mia.manager@example.com"), QUESTION, SOURCE)
    assert no.value.code == "STOPPED" and "Everything was stopped" in no.value.detail


def test_an_answer_that_cannot_be_fetched_is_not_an_error(monkeypatch):
    def down(*args, **kwargs):
        raise Refused("CHECK_FAILED", "Safe Query could not be reached.")

    monkeypatch.setattr(try_it, "_front_door", down)
    assert try_it.answer("q-any") == {"rows": [], "reason": "Safe Query could not be reached."}

"""Milestone 10: the control dashboard.

Done when: the manager can sign in, follow a request live, read the plain-words details,
stop it, and report a wrong answer.

The tests sign in exactly like a browser does (the stand-in sign-in's own login page).
Inside Docker the sign-in and the dashboard have other addresses than on the PC, so the
test browser swaps them; everything else is the real flow.
"""
import html
import os
import re
import time

import httpx
import pytest

from conftest import assert_nothing_private
from safe_query import controls, limits, service, store
from safe_query.contract import AskRequest
from safe_query.signin import Identity
from test_m9_monitor import end_job, start_slow, wait_until

DASH = "http://safe-query-dashboard:8090"
SWAPS = {"http://localhost:8180": "http://sign-in:8080", "http://localhost:8090": DASH}
SOURCE = "sqlserver_trades"
WHY = "testing the dashboard"
TEST_AGENT = Identity("agent", "test-agent")


def inside(url: str) -> str:
    for public, internal in SWAPS.items():
        url = url.replace(public, internal)
    return url


def sign_in(user: str) -> httpx.Client:
    # Give up idle connections well before the server does (5 s): reusing one just then drops the request.
    c = httpx.Client(follow_redirects=False, timeout=60, limits=httpx.Limits(keepalive_expiry=2))
    r = c.get(f"{DASH}/login")
    assert r.status_code == 302 and r.headers["location"].startswith("http://localhost:8180/")
    page = c.get(inside(r.headers["location"]))
    action = html.unescape(re.search(r'<form[^>]*id="kc-form-login"[^>]*action="([^"]+)"', page.text).group(1))
    r = c.post(inside(action), data={"username": user, "password": os.environ["PERSON_PASSWORD"],
                                     "credentialId": ""})
    assert r.status_code == 302, r.text[:300]
    r = c.get(inside(r.headers["location"]))  # back at the dashboard with the code
    assert r.status_code == 303, r.text[:300]
    return c


def csrf(c: httpx.Client, path: str = "/") -> str:
    return re.search(r'name="csrf" (?:value|content)="([^"]+)"', c.get(f"{DASH}{path}").text).group(1)


@pytest.fixture(scope="module")
def manager():
    c = sign_in("mia.manager")
    yield c
    c.close()


@pytest.fixture(scope="module")
def viewer():
    c = sign_in("vic.viewer")
    yield c
    c.close()


def background_question(question: str):
    limits.set_limit("test-agent", SOURCE, "quick_wait_s", 0.5, "tests@example.com", "dashboard test")
    try:
        return service.ask(TEST_AGENT, AskRequest(question=question, why=WHY, source=SOURCE))
    finally:
        limits.set_limit("test-agent", SOURCE, "quick_wait_s", 30, "tests@example.com", "back to default")


# --- sign-in -------------------------------------------------------------------------------------------
def test_nobody_gets_in_without_signing_in():
    r = httpx.get(f"{DASH}/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"
    assert httpx.get(f"{DASH}/api/overview").status_code == 401
    assert httpx.post(f"{DASH}/stop-everything", data={"why": "no sign-in"}, follow_redirects=False).status_code == 303
    assert not controls.stops.everything_stopped()


def test_the_manager_signs_in(manager):
    r = manager.get(f"{DASH}/")
    assert r.status_code == 200 and "mia.manager" in r.text and "Requests" in r.text
    assert "Stop everything" in r.text
    data = manager.get(f"{DASH}/api/overview").json()
    assert {"numbers", "requests", "long_queries", "stopped_everything"} <= set(data)


# --- follow a request live, read the plain words ---------------------------------------------------------
def test_follow_a_request_live_and_read_the_plain_words(manager, private_values):
    out = background_question("How many trades did each desk make in 2025?")
    assert out.status == "running"
    seen_status, seen_passed = [], []
    end = time.time() + 300
    while time.time() < end:
        j = manager.get(f"{DASH}/api/jobs/{out.job_id}").json()
        seen_status.append(j["status"])
        seen_passed.append(sum(s["state"] == "passed" for s in j["steps"]["steps"]))
        if j["status"] != "running":
            break
        time.sleep(1)
    assert seen_status[0] == "running" and seen_status[-1] == "answered"
    assert seen_passed[-1] == 7 and seen_passed == sorted(seen_passed)  # the picture moved forward, live
    assert "rows" not in j and j["result_shape"]["rows"] == 4  # the shape only, never the rows

    page = manager.get(f"{DASH}/jobs/{out.job_id}").text
    assert "The seven steps, live" in page and "This is wrong" in page and "Technical details" in page

    first = j["events"][0]["event_id"]
    plain = manager.get(f"{DASH}/api/steps/{first}/plain").json()
    assert plain["text"] and plain["by"] in ("Explainer", "fixed rule")
    assert manager.get(f"{DASH}/api/steps/{first}/plain").json() == plain  # written once, then kept
    assert_nothing_private([[page, str(j)]], private_values)


def test_the_dashboard_never_shows_real_values(manager, private_values):
    out = service.ask(TEST_AGENT, AskRequest(question="Show the names and emails of 3 clients.", why=WHY,
                                             source=SOURCE))
    from conftest import finished

    out = finished(TEST_AGENT, out)
    page = manager.get(f"{DASH}/jobs/{out.job_id}").text
    api = manager.get(f"{DASH}/api/jobs/{out.job_id}").text
    assert_nothing_private([[page, api]], private_values)
    for row in out.rows:  # not even masked rows
        for value in row.values():
            if isinstance(value, str) and value != "***" and len(value) > 3:
                assert value not in page


# --- stop it ---------------------------------------------------------------------------------------------
def test_the_manager_stops_a_request(manager):
    job_id, rq, t = start_slow()
    try:
        page = manager.get(f"{DASH}/jobs/{job_id}?action=stop").text  # the link in the long-query mail
        assert "Stop this request?" in page
        token = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
        assert manager.post(f"{DASH}/jobs/{job_id}/stop", data={"why": "testing", "csrf": "wrong"}).status_code == 403
        assert rq.is_running()
        r = manager.post(f"{DASH}/jobs/{job_id}/stop", data={"why": "it is not needed any more", "csrf": token})
        assert r.status_code == 303
        t.join(10)
        assert rq.state == "stopped" and rq.failure.kind == "STOPPED"
        row = store.one("SELECT responsible, why FROM audit_log WHERE job_id = %s AND event = 'stop'", (job_id,))
        assert row == {"responsible": "mia.manager@example.com", "why": "it is not needed any more"}
    finally:
        rq.stop()
        end_job(job_id)


def test_continue_from_the_mail_link(manager):
    job_id, rq, t = start_slow()
    try:
        page = manager.get(f"{DASH}/jobs/{job_id}?action=continue").text
        assert "Let this query run longer?" in page
        token = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
        r = manager.post(f"{DASH}/jobs/{job_id}/continue", data={"why": "month end needs it", "csrf": token})
        assert r.status_code == 303
        assert store.one("SELECT continued_by FROM query_jobs WHERE job_id = %s", (job_id,))["continued_by"] == \
            "mia.manager@example.com"
    finally:
        rq.stop()
        end_job(job_id)


# --- report a wrong answer -------------------------------------------------------------------------------
def test_the_manager_reports_a_wrong_answer(manager):
    out = service.ask(Identity("agent", "knowledge-base-agent"),
                      AskRequest(template="list_objects", why=WHY, source=SOURCE))
    assert out.status == "answered"
    token = csrf(manager, f"/jobs/{out.job_id}")
    r = manager.post(f"{DASH}/jobs/{out.job_id}/wrong", data={"why": "a table is missing", "csrf": token})
    assert r.status_code == 303
    f = store.one("SELECT reporter, why FROM feedback WHERE job_id = %s", (out.job_id,))
    assert f == {"reporter": "mia.manager@example.com", "why": "a table is missing"}
    assert out.job_id in manager.get(f"{DASH}/reports").text
    assert "reported wrong" in manager.get(f"{DASH}/jobs/{out.job_id}").text.lower()


# --- who may press what ---------------------------------------------------------------------------------
def test_a_viewer_sees_but_cannot_press(viewer):
    page = viewer.get(f"{DASH}/").text
    assert "vic.viewer" in page and "Stop everything" not in page
    token = csrf(viewer, "/settings")
    assert viewer.post(f"{DASH}/stop-everything", data={"why": "viewer", "csrf": token}).status_code == 403
    r = viewer.post(f"{DASH}/settings", data={"agent": "test-agent", "source": SOURCE, "name": "record_rows",
                                               "value": "6", "why": "viewer", "csrf": token})
    assert r.status_code == 403
    assert "only managers can change it" in viewer.get(f"{DASH}/settings").text
    assert not controls.stops.everything_stopped()


def test_stop_everything_and_resume_from_the_dashboard():
    lead = sign_in("tom.techlead")
    try:
        token = csrf(lead)
        assert lead.post(f"{DASH}/stop-everything", data={"why": "testing from the dashboard", "csrf": token}
                         ).status_code == 303
        assert "Everything is stopped" in lead.get(f"{DASH}/").text
        out = service.ask(Identity("agent", "knowledge-base-agent"),
                          AskRequest(template="list_objects", why=WHY, source=SOURCE))
        assert out.status == "stopped"
        assert lead.post(f"{DASH}/resume", data={"why": "test done", "csrf": token}).status_code == 303
        assert "Safe Query is running" in lead.get(f"{DASH}/").text
    finally:
        if controls.stops.everything_stopped():
            controls.resume(Identity("person", "tom.techlead", ("tech-leads",), "tom.techlead@example.com"),
                            "test cleanup")
        lead.close()


def test_settings_keep_to_their_ceilings_and_are_recorded(manager):
    token = csrf(manager, "/settings")
    base = {"agent": "limits-test-agent", "source": SOURCE, "name": "record_rows", "csrf": token}
    r = manager.post(f"{DASH}/settings", data={**base, "value": "999999", "why": "too much"})
    assert r.status_code == 403 and "ceiling" in r.text
    r = manager.post(f"{DASH}/settings", data={**base, "value": "7", "why": "a test change"})
    assert r.status_code == 303
    assert limits.get("limits-test-agent", SOURCE, "record_rows") == 7
    row = store.one("SELECT changed_by, why FROM settings WHERE agent = 'limits-test-agent' AND switch = 'record_rows' "
                    "ORDER BY setting_id DESC LIMIT 1")
    assert row == {"changed_by": "mia.manager@example.com", "why": "a test change"}
    limits.set_limit("limits-test-agent", SOURCE, "record_rows", 5, "tests@example.com", "back to default")

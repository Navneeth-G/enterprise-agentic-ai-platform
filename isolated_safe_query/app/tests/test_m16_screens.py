"""Tasks 7 to 10: screens in plain words, one "Needs you" page, a story per request, and How it works."""
import html
import re
import uuid

import pytest

from conftest import SOURCE, assert_nothing_private, finished
from safe_query import agents, service, store
from safe_query.contract import AskRequest
from safe_query.dashboard import data, words
from safe_query.signin import Identity
from test_m10_dashboard import DASH, csrf, manager, sign_in  # noqa: F401  (manager: a fixture)

WHY = "testing the screens"
KB = Identity("agent", "knowledge-base-agent")


@pytest.fixture(scope="module")
def olga():
    c = sign_in("olga.owner")
    yield c
    c.close()


@pytest.fixture(scope="module")
def developer():
    c = sign_in("dev.developer")
    yield c
    c.close()


def template_job(agent=KB, source=SOURCE) -> str:
    return service.ask(agent, AskRequest(template="list_objects", why=WHY, source=source)).job_id


@pytest.fixture
def suggestion():
    """One label suggestion waiting for a person."""
    column = "MADE_UP_" + uuid.uuid4().hex[:8].upper()
    row = store.one(
        "INSERT INTO label_suggestions (source, schema_name, table_name, column_name, suggested_label, why, profile, "
        "instructions) VALUES (%s,'DBO','TRADES',%s,'safe','made up for a test','{}'::jsonb,'test') "
        "RETURNING suggestion_id", (SOURCE, column))
    yield row["suggestion_id"]
    if not store.one("SELECT 1 FROM label_decisions WHERE suggestion_id = %s", (row["suggestion_id"],)):
        from safe_query import label_helper

        label_helper.decide(row["suggestion_id"], "olga.owner@example.com", "turned_down", why="test")


# --- task 7: plain words -------------------------------------------------------------------------
def test_times_durations_and_status_are_in_words():
    assert words.when("2026-12-21T15:43:08+00:00") == "21 Dec 2026, 15:43 UTC"
    assert words.when(None) == ""
    assert words.duration(14400) == "4 hours" and words.duration(3600) == "1 hour"
    assert words.duration(30) == "30 seconds" and words.duration(120) == "2 minutes"
    assert words.status_words("need_more_info") == "Asked a question back"


def test_the_first_page_shows_words_not_codes(manager):
    template_job(Identity("agent", "limits-test-agent"), "oracle_trades")   # not a source of this agent
    page = manager.get(f"{DASH}/").text
    assert "This agent may not use this source." in page and "SOURCE_NOT_ALLOWED" not in page
    assert not re.search(r"\d{4}-\d\d-\d\dT\d\d:\d\d", page)


def test_the_request_page_keeps_the_raw_status_for_the_live_refresh(manager):
    job_id = template_job()
    assert 'data-status="answered"' in manager.get(f"{DASH}/jobs/{job_id}").text


def test_a_settings_card_starts_with_a_sentence(manager):
    page = manager.get(f"{DASH}/settings").text
    assert "May read data and definitions. May not change anything." in page
    assert "<summary>Change</summary>" in page and "4 hours" in page


# --- task 8: needs you, three menu items ---------------------------------------------------------
def test_the_menu_has_three_items(manager):
    nav = re.search(r"<nav>(.*?)</nav>", manager.get(f"{DASH}/").text, re.S).group(1)
    assert [t.split(" (")[0].strip() for t in re.findall(r">([^<]+)</a>", nav)] == ["Needs you", "Requests", "Settings"]


def test_a_data_owner_can_decide_a_label_from_needs_you(olga, suggestion):
    page = olga.get(f"{DASH}/needs-you").text
    assert f"/labels/{suggestion}" in page and "Confirm" in page
    r = olga.post(f"{DASH}/labels/{suggestion}",
                  data={"decision": "turned_down", "why": "test", "back": "/needs-you",
                        "csrf": csrf(olga, "/needs-you")})
    assert r.status_code == 303 and r.headers["location"].startswith("/needs-you")


def test_a_manager_sees_what_waits_for_others(manager, suggestion):
    page = manager.get(f"{DASH}/needs-you").text
    assert f"/labels/{suggestion}" not in page and "data owner or tech lead" in page
    assert "Needs you" in manager.get(f"{DASH}/").text


def test_back_only_goes_to_needs_you(olga, suggestion):
    r = olga.post(f"{DASH}/labels/{suggestion}",
                  data={"decision": "turned_down", "why": "test", "back": "https://example.com/elsewhere",
                        "csrf": csrf(olga, "/needs-you")})
    assert r.status_code == 303 and r.headers["location"].startswith("/labels")


# --- task 9: a story for each request ------------------------------------------------------------
def test_a_finished_request_has_a_story_written_once(manager, private_values):
    out = finished(KB, service.ask(KB, AskRequest(question="How many desks are there?", why=WHY, source=SOURCE)))
    first = manager.get(f"{DASH}/api/jobs/{out.job_id}/story").json()
    assert first["text"] and first["by"] in ("Explainer", "fixed rule")
    assert manager.get(f"{DASH}/api/jobs/{out.job_id}/story").json() == first
    assert_nothing_private([[first["text"]]], private_values)
    assert 'id="story"' in manager.get(f"{DASH}/jobs/{out.job_id}").text


def test_without_the_model_the_story_is_fixed_sentences(monkeypatch):
    job_id = template_job()

    def no_model(*args, **kwargs):
        raise agents.ModelUnavailable("no model")

    monkeypatch.setattr(agents, "ask", no_model)
    out = data.story(job_id)
    assert out["by"] == "fixed rule" and "knowledge-base-agent" in out["text"] and "Answered" in out["text"]


def test_the_story_is_written_again_when_the_request_moves_on(monkeypatch):
    job_id = template_job()

    def no_model(*args, **kwargs):
        raise agents.ModelUnavailable("no model")

    monkeypatch.setattr(agents, "ask", no_model)
    assert "Answered" in data.story(job_id)["text"]
    store.execute("UPDATE query_jobs SET status = 'stopped', updated_at = now() WHERE job_id = %s", (job_id,))
    assert "Stopped" in data.story(job_id)["text"]     # no new step, but the story must not stay old


# --- task 10: how it works, and for developers ---------------------------------------------------
def test_how_it_works_names_the_concepts(manager):
    page = manager.get(f"{DASH}/how-it-works").text
    assert all(w in page for w in ["Harness", "Loop", "Evals", "Guardrails", "Human in the loop"])
    assert "For developers" not in page


def test_developers_get_links_and_reason_codes(developer):
    page = html.unescape(developer.get(f"{DASH}/dev/connect").text)
    assert "http://localhost:8000/docs" in page and "TOO_BIG" in page and "http://localhost:8000/mcp/" in page
    assert "async def _ask_mcp" in page and ">Copy</button>" in page  # the example agent, ready to copy
    assert 'href="http://localhost:18888"' in page and "describe_table" in page


def test_how_it_works_has_no_developer_part(manager, developer):
    for client in (manager, developer):
        page = client.get(f"{DASH}/how-it-works").text
        assert "For developers" not in page and "TOO_BIG" not in page
    assert manager.get(f"{DASH}/dev/connect").status_code == 403


def test_a_request_links_to_its_ai_records(developer):
    job_id = template_job()
    assert f"/project/safe-query/sessions/{job_id}" in developer.get(f"{DASH}/jobs/{job_id}").text

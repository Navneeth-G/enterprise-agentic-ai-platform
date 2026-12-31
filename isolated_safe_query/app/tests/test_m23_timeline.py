"""One request as a timeline (SAFE_QUERY_REDESIGN_PLAN.md, task 5)."""
import html
import re
from pathlib import Path

import pytest

from conftest import SOURCE, assert_nothing_private, finished
from safe_query import audit, runner, service, store, telemetry
from safe_query.contract import AskRequest
from safe_query.dashboard import timeline
from test_m10_dashboard import DASH
from test_m16_screens import KB, WHY, developer, template_job  # noqa: F401  (developer: a fixture)

QUESTION = "How many desks are there?"


def ask():
    return finished(KB, service.ask(KB, AskRequest(question=QUESTION, why=WHY, source=SOURCE)))


@pytest.fixture(scope="module")
def asked():
    out = ask()
    assert out.status == "answered", (out.reason_code, out.reason)
    return out.job_id


def bar(job_id: str, actor: str) -> dict:
    return next(b for b in timeline.build(job_id)["bars"] if b["actor"] == actor)


def test_the_timeline_shows_each_step_with_time_and_tokens(developer, asked):
    built = timeline.build(asked)
    writer = bar(asked, "Query writer")
    assert writer["calls"] and writer["tokens"] > 0 and writer["seconds"] > 0
    assert built["tokens"] >= writer["tokens"] and built["total_s"] >= writer["seconds"]
    assert built["money"] is None and built["tries"] >= 1 and built["max_tries"] == 3
    assert bar(asked, "fixed rule")["calls"] == []  # a fixed rule calls no model
    page = html.unescape(developer.get(f"{DASH}/dev/requests/{asked}").text)
    for part in ("context", "query writing", "guardrails", "execution", "Query writer", f"{built['tokens']:,}"):
        assert part in page, part


def test_every_bar_fits_in_the_line(asked):
    for job_id in (asked, template_job()):
        bars = timeline.build(job_id)["bars"]
        assert bars
        for b in bars:
            assert 0 <= b["start_pct"] <= 100 and b["width_pct"] >= 0
            assert b["start_pct"] + b["width_pct"] <= 100.001


def test_a_developer_reads_what_an_agent_was_given(developer, asked, private_values):
    step = bar(asked, "Query writer")["event_id"]
    page = developer.get(f"{DASH}/dev/requests/{asked}?step={step}").text
    text = html.unescape(page)
    assert "Given" in text and "Answered" in text and QUESTION in text and '"query"' in text
    assert_nothing_private([[text]], private_values)
    assert QUESTION not in html.unescape(developer.get(f"{DASH}/dev/requests/{asked}?step=0").text.split("</table>")[-1])


def test_an_old_request_says_it_was_not_recorded(developer):
    job_id = runner.new_job_id()  # a question asked before agent calls were recorded
    store.execute("INSERT INTO query_jobs (job_id, agent, source, status) VALUES (%s, %s, %s, 'answered')",
                  (job_id, KB.name, SOURCE))
    audit.record(job_id, "received", agent=KB.name, request=QUESTION, why=WHY, source=SOURCE, status="received")
    page = developer.get(f"{DASH}/dev/requests/{job_id}")
    assert page.status_code == 200 and "not recorded for this request" in page.text
    assert developer.get(f"{DASH}/dev/requests/q-there-is-none").status_code == 403


def test_a_running_request_refreshes_itself(developer):
    job_id = runner.new_job_id()
    store.execute("INSERT INTO query_jobs (job_id, agent, source, status) VALUES (%s, %s, %s, 'running')",
                  (job_id, KB.name, SOURCE))
    try:
        page = developer.get(f"{DASH}/dev/requests/{job_id}").text
        assert 'data-status="running"' in page and "reloadWhileRunning" in page
    finally:
        store.execute("UPDATE query_jobs SET status = 'stopped', updated_at = now() WHERE job_id = %s", (job_id,))
    assert 'data-status="stopped"' in developer.get(f"{DASH}/dev/requests/{job_id}").text


def test_an_unexpected_error_is_on_the_timeline(monkeypatch, developer):
    def broken(*args, **kwargs):
        raise ValueError("boom near 'Greta Moreau' for greta.moreau@example.com")

    monkeypatch.setattr(telemetry, "step_span", broken)
    out = ask()
    assert out.status == "failed" and out.reason_code == "INTERNAL_ERROR"
    monkeypatch.undo()
    error = next(b for b in timeline.build(out.job_id)["bars"] if b["name"] == "error")
    assert error["step"] == 0 and error["actor"] == "fixed rule" and error["decision"] == "no"
    assert "ValueError" in error["reason"] and "boom" in error["reason"]
    assert "Greta" not in error["reason"] and "greta.moreau@" not in error["reason"]
    assert "ValueError" in developer.get(f"{DASH}/dev/requests/{out.job_id}").text


def test_every_script_function_a_page_calls_is_there():
    here = Path(timeline.__file__).parent
    script = (here / "static" / "live.js").read_text(encoding="utf-8")
    given = {n.strip() for n in re.search(r"return \{([^}]*)\};\s*\}\)\(\);\s*$", script).group(1).split(",")}
    called = {n for t in (here / "templates").glob("*.html")
              for n in re.findall(r"SafeQuery\.(\w+)\(", t.read_text(encoding="utf-8"))}
    assert called and not called - given


def test_a_ready_made_query_says_no_ai_was_used(developer):
    job_id = template_job()
    listed = developer.get(f"{DASH}/dev/requests").text
    row = listed[listed.index(f'href="/dev/requests/{job_id}"'):].split("</tr>")[0]
    assert "no AI" in row and "not recorded" not in row
    page = html.unescape(developer.get(f"{DASH}/dev/requests/{job_id}").text)
    assert "no AI model" in page and "not recorded" not in page

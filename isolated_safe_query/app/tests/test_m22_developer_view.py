"""The developer view and its request list (SAFE_QUERY_REDESIGN_PLAN.md, task 4)."""
import datetime as dt
import html
import re

from safe_query import records
from safe_query.reasons import describe
from test_m10_dashboard import DASH, manager  # noqa: F401  (a fixture)
from test_m16_screens import developer, template_job  # noqa: F401  (developer: a fixture)

TODAY = dt.datetime.now(dt.timezone.utc).date()


def row_of(page: str, job_id: str) -> str | None:
    found = [r for r in re.findall(r"<tr>.*?</tr>", page, re.S) if job_id in r]
    return found[0] if found else None


def listed(client, job_id: str, query: str = "") -> str | None:
    r = client.get(f"{DASH}/dev/requests?agent=knowledge-base-agent&{query}")
    assert r.status_code == 200
    return row_of(r.text, job_id)


def test_a_developer_sees_every_request_and_its_tokens(developer):
    job_id = template_job()
    records.save_call(job_id, "explainer", "7", "test-model", dt.datetime.now(dt.timezone.utc), 5, 4111, 222, "ok",
                      {}, {})
    row = row_of(developer.get(f"{DASH}/dev/requests").text, job_id)
    assert row and "4,333" in row and f'href="/dev/requests/{job_id}"' in row
    other = template_job()  # no agent was called for it
    assert "4,333" not in row_of(developer.get(f"{DASH}/dev/requests").text, other)


def test_requests_can_be_found_by_status_agent_and_date(developer):
    job_id = template_job()
    assert listed(developer, job_id, f"status=answered&day_from={TODAY}&day_to={TODAY}")
    assert not listed(developer, job_id, "status=refused")
    assert not listed(developer, job_id, f"day_to={TODAY - dt.timedelta(days=1)}")
    assert not listed(developer, job_id, "reason=TABLE_NOT_ALLOWED")
    assert not row_of(developer.get(f"{DASH}/dev/requests?agent=test-agent").text, job_id)


def test_a_date_that_is_not_a_date_is_ignored(developer):
    job_id = template_job()
    assert listed(developer, job_id, "day_from=yesterday&day_to=&page=first")


def test_a_manager_cannot_open_the_developer_view(manager):  # noqa: F811
    for path in ("/dev/requests", "/view/developer"):
        r = manager.get(f"{DASH}{path}")
        assert r.status_code == 403
        assert describe("NOT_ALLOWED") in html.unescape(r.text) and "<table" not in r.text
    assert "Developer view" not in manager.get(f"{DASH}/").text


def test_the_menu_follows_the_view(developer):
    inside = developer.get(f"{DASH}/dev/requests").text
    for path in ("/dev/requests", "/dev/agents", "/dev/quality", "/dev/health", "/dev/connect", "/view/simple"):
        assert f'href="{path}"' in inside
    assert 'href="/needs-you"' not in inside
    outside = developer.get(f"{DASH}/").text
    assert 'href="/view/developer"' in outside and 'href="/needs-you"' in outside
    assert 'href="/dev/agents"' not in outside
    for name, goes_to in (("simple", "/"), ("developer", "/dev/requests")):
        r = developer.get(f"{DASH}/view/{name}")
        assert r.status_code == 303 and r.headers["location"] == goes_to
    assert developer.get(f"{DASH}/view/anything").status_code == 403

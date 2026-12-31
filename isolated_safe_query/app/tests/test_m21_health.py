"""Each part checked every minute (SAFE_QUERY_REDESIGN_PLAN.md, task 3)."""
import datetime as dt
import os
import time
import uuid

import pytest

from conftest import pg_admin
from safe_query import health, store


@pytest.fixture
def part():
    """A made-up part, removed afterwards so it never shows on the Health page."""
    name = f"test part {uuid.uuid4().hex[:8]}"
    yield name
    with pg_admin() as conn:
        conn.execute("DELETE FROM safe_query.part_state WHERE part LIKE %s", (name + "%",))
        conn.execute("DELETE FROM safe_query.part_changes WHERE part LIKE %s", (name + "%",))


def down(message="it is away"):
    def check():
        raise RuntimeError(message)
    return check


def state(name):
    return next(p for p in health.latest() if p["part"] == name)


def changes(name):
    return store.query("SELECT up FROM part_changes WHERE part = %s ORDER BY change_id", (name,))


def test_the_real_parts_are_up():
    found = {p["part"]: p for p in health.check_once()}
    assert {"AI model", "sign-in service", "mail service", "audit copy store"} <= set(found)
    assert [p for p in found.values() if not p["up"]] == []
    assert len(found) >= 6  # both sample databases too


def test_a_part_that_fails_is_down_with_its_error(monkeypatch, part):
    monkeypatch.setattr(health, "checks", lambda: {part: down()})
    health.check_once()
    assert not state(part)["up"] and state(part)["detail"] == "RuntimeError: it is away"


def test_a_change_is_kept_once(monkeypatch, part):
    monkeypatch.setattr(health, "checks", lambda: {part: down()})
    health.check_once()
    first = state(part)["since"]
    health.check_once()
    assert [c["up"] for c in changes(part)] == [False] and state(part)["since"] == first
    monkeypatch.setattr(health, "checks", lambda: {part: lambda: None})
    health.check_once()
    assert [c["up"] for c in changes(part)] == [False, True]
    assert state(part)["up"] and state(part)["since"] > first and state(part)["detail"] == ""


def test_old_checks_mean_safe_query_is_not_answering():
    now = dt.datetime.now(dt.timezone.utc)
    old = [{"part": "AI model", "up": True, "checked_at": now - dt.timedelta(seconds=181)}]
    assert health.summary(old) == {"ok": False, "sentence": "Safe Query is not answering."}
    fresh = [{"part": "AI model", "up": True, "checked_at": now}]
    assert health.summary(fresh) == {"ok": True, "sentence": "All is well. Safe Query is answering."}
    broken = [{"part": "AI model", "up": False, "checked_at": now}]
    assert health.summary(broken) == {
        "ok": False, "sentence": "The AI model is not reachable. Some questions will fail until it is back."}


def test_a_hanging_check_does_not_stop_the_others(monkeypatch, part):
    monkeypatch.setattr(health, "TIMEOUT_S", 1)
    monkeypatch.setattr(health, "checks",
                        lambda: {f"{part} slow": lambda: time.sleep(30), f"{part} quick": lambda: None})
    started = time.time()
    found = {p["part"]: p for p in health.check_once()}
    assert time.time() - started < 10
    assert found[f"{part} quick"]["up"] and not found[f"{part} slow"]["up"]
    assert found[f"{part} slow"]["detail"].startswith("TimeoutError")


def test_a_detail_never_holds_a_password(monkeypatch, part):
    secret = os.environ["SQ_READER_PASSWORD"]
    monkeypatch.setattr(health, "checks", lambda: {part: down(f"login failed, pwd={secret};")})
    health.check_once()
    assert secret not in state(part)["detail"] and "***" in state(part)["detail"]

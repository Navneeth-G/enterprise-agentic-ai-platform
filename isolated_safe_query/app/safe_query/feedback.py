"""When an answer is wrong (architecture section 19): the human feedback loop.

Anyone reports it (an agent with "report", a person with "This is wrong"). A developer
or data owner confirms the right query. Then Safe Query learns, without retraining:
the right query becomes a verified example, the question joins the test list, and a
wrong meaning is fixed in the catalog. The reporter is told the outcome.
"""
from __future__ import annotations

from . import audit, runner, store
from .guardrails import sql_guard
from .reasons import Refused, describe


def report(job_id: str, reporter: str, why: str) -> dict:
    row = store.one("INSERT INTO feedback (job_id, reporter, why) VALUES (%s, %s, %s) RETURNING feedback_id",
                    (job_id, reporter, audit.hide(why)))
    store.execute("INSERT INTO feedback_events (feedback_id, status, by_whom) VALUES (%s, 'open', %s)",
                  (row["feedback_id"], reporter))
    audit.record(job_id, "reported wrong", agent=reporter, why=audit.hide(why), status="open")
    return {"status": "open", "feedback_id": row["feedback_id"], "job_id": job_id}


def status(feedback_id: int) -> dict:
    f = store.one("SELECT * FROM feedback WHERE feedback_id = %s", (feedback_id,))
    if not f:
        raise Refused("UNKNOWN_REPORT")
    last = store.one("SELECT status, by_whom, reason, created_at FROM feedback_events WHERE feedback_id = %s "
                     "ORDER BY event_id DESC LIMIT 1", (feedback_id,))
    return {"feedback_id": feedback_id, "job_id": f["job_id"], "reporter": f["reporter"], "status": last["status"],
            "reason": last["reason"], "decided_by": last["by_whom"] if last["status"] != "open" else None}


def open_reports() -> list[dict]:
    return store.query(
        "SELECT f.*, j.agent, j.source, j.query FROM feedback f LEFT JOIN query_jobs j ON j.job_id = f.job_id "
        "WHERE (SELECT status FROM feedback_events e WHERE e.feedback_id = f.feedback_id "
        "       ORDER BY event_id DESC LIMIT 1) = 'open' ORDER BY f.feedback_id")


def _question_of(job_id: str) -> str | None:
    row = store.one("SELECT request FROM audit_log WHERE job_id = %s AND event = 'received' ORDER BY audit_id LIMIT 1",
                    (job_id,))
    return row["request"] if row else None


def confirm(feedback_id: int, by_whom: str, right_query: str, why: str,
            meaning_fix: dict | None = None) -> dict:
    """A person confirms the mistake and gives the right query. meaning_fix, if a meaning was wrong:
    {"table": "dbo.TRADES", "column": "status", "meaning": "..."}."""
    f = status(feedback_id)
    if f["status"] != "open":
        raise Refused("ALREADY_DECIDED")
    job = store.one("SELECT agent, source FROM query_jobs WHERE job_id = %s", (f["job_id"],))
    if not job:
        raise Refused("UNKNOWN_JOB")
    question = _question_of(f["job_id"])
    if not question or question == "(query typed by hand)":
        raise Refused("BAD_REQUEST", "This job has no plain-words question to learn from.")

    # The right query must pass the same guardrails as any query, for the agent that asked.
    ctx = runner.guard_context(job["agent"], job["source"])
    guard = sql_guard.check(right_query, ctx)
    if not guard.ok:
        raise Refused(guard.code, f"The right query does not pass the guardrails: {guard.reason}")

    example = store.one(
        "INSERT INTO verified_examples (source, question, query, origin, approved_by, feedback_id) "
        "VALUES (%s,%s,%s,'corrected mistake',%s,%s) RETURNING example_id",
        (job["source"], question, right_query, by_whom, feedback_id))
    test = store.one(
        "INSERT INTO test_questions (source, agent, question, reference_query, feedback_id, added_by) "
        "VALUES (%s,%s,%s,%s,%s,%s) RETURNING question_id",
        (job["source"], job["agent"], question, right_query, feedback_id, by_whom))
    fix_id = None
    if meaning_fix:
        fix_id = store.one(
            "INSERT INTO catalog_fixes (source, table_name, column_name, meaning, feedback_id, by_whom) "
            "VALUES (%s,%s,%s,%s,%s,%s) RETURNING fix_id",
            (job["source"], meaning_fix["table"].upper(), meaning_fix["column"].upper(), meaning_fix["meaning"],
             feedback_id, by_whom))["fix_id"]
    store.execute("INSERT INTO feedback_events (feedback_id, status, by_whom, right_query, reason) "
                  "VALUES (%s,'confirmed',%s,%s,%s)", (feedback_id, by_whom, right_query, audit.hide(why)))
    audit.record(f["job_id"], "report confirmed", agent=f["reporter"], status="confirmed", why=audit.hide(why),
                 responsible=by_whom)
    return {"feedback_id": feedback_id, "status": "confirmed", "example_id": example["example_id"],
            "test_question_id": test["question_id"], "catalog_fix_id": fix_id}


def add_test(job_id: str, right_query: str, by_whom: str) -> int:
    """A request's question and the right query for it join the test questions, without a report."""
    job = store.one("SELECT agent, source FROM query_jobs WHERE job_id = %s", (job_id,))
    if not job:
        raise Refused("UNKNOWN_JOB")
    question = _question_of(job_id)
    if not question or question == "(query typed by hand)" or "***" in question:
        raise Refused("BAD_REQUEST", "This job has no plain-words question to test with.")
    guard = sql_guard.check(right_query, runner.guard_context(job["agent"], job["source"]))
    if not guard.ok:
        raise Refused(guard.code, f"The right query does not pass the guardrails: {guard.reason}")
    test = store.one(
        "INSERT INTO test_questions (source, agent, question, reference_query, added_by) "
        "VALUES (%s,%s,%s,%s,%s) RETURNING question_id",
        (job["source"], job["agent"], question, right_query, by_whom))
    audit.record(job_id, "added to the test questions", agent=job["agent"], responsible=by_whom)
    return test["question_id"]


def turn_down(feedback_id: int, by_whom: str, why: str) -> dict:
    f = status(feedback_id)
    if f["status"] != "open":
        raise Refused("ALREADY_DECIDED")
    store.execute("INSERT INTO feedback_events (feedback_id, status, by_whom, reason) VALUES (%s,'turned_down',%s,%s)",
                  (feedback_id, by_whom, audit.hide(why)))
    audit.record(f["job_id"], "report turned down", agent=f["reporter"], status="turned_down", why=audit.hide(why),
                 responsible=by_whom)
    return {"feedback_id": feedback_id, "status": "turned_down", "reason": why or describe("BAD_REQUEST")}

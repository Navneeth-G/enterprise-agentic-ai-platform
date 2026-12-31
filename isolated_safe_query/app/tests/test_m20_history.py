"""The history of test runs (SAFE_QUERY_REDESIGN_PLAN.md, task 2)."""
import datetime as dt
import uuid

import pytest
import yaml

from conftest import pg_admin, sample_db_admin
from safe_query import evals
from safe_query.dashboard import data


def report(right: int = 1) -> dict:
    case = {"id": 1, "kind": "easy", "question": "How many desks are there?", "right": True, "status": "answered",
            "reason_code": None, "query": "SELECT COUNT(*) FROM dbo.DESKS", "job_id": "q-test", "seconds": 1.5}
    wrong = {**case, "id": "r7", "right": False, "question": "Which client is Zzq?", "status": "refused",
             "reason_code": "TOO_BIG", "query": "SELECT 1 FROM dbo.CLIENTS WHERE client_name = 'Zzq Qzz'"}
    return {"model": "test-model", "instructions": {"query_writer": "5"}, "per_agent": {}, "right": right,
            "total": 2, "results": [case, wrong]}


@pytest.fixture(autouse=True)
def no_pretend_runs_left():
    """The made-up runs would otherwise show as the latest score on the dashboard."""
    yield
    with pg_admin() as conn:
        conn.execute("DELETE FROM safe_query.test_run_cases WHERE run_id IN "
                     "(SELECT run_id FROM safe_query.test_runs WHERE asked_by LIKE 'test-%')")
        conn.execute("DELETE FROM safe_query.test_runs WHERE asked_by LIKE 'test-%'")


def save(asked_by: str) -> int:
    return evals.save_run(report(), dt.datetime.now(dt.timezone.utc), asked_by)


def test_a_finished_run_is_kept_with_its_cases():
    who = f"test-{uuid.uuid4().hex[:8]}"
    run_id = save(who)
    latest = evals.runs(1)[0]
    assert (latest["run_id"], latest["asked_by"], latest["right_count"], latest["total"]) == (run_id, who, 1, 2)
    cases = {c["case_id"]: c for c in evals.cases(run_id)}
    assert cases["1"]["is_right"] and not cases["r7"]["is_right"]
    assert cases["r7"]["reason_code"] == "TOO_BIG" and "Zzq Qzz" not in cases["r7"]["query"]


def test_the_dashboard_score_comes_from_the_last_run():
    save("test-score")
    score = data.numbers()["score"]
    assert (score["right"], score["total"]) == (1, 2) and score["when"]


def test_a_part_run_is_not_kept():
    before = [r["run_id"] for r in evals.runs(1)]
    evals.run(lambda sql, source: [], only=[-1])
    assert [r["run_id"] for r in evals.runs(1)] == before


def test_reference_queries_run_without_the_admin_login(monkeypatch):
    spec = yaml.safe_load(evals.QUESTIONS.read_text(encoding="utf-8"))
    queries = [q["reference"] for q in spec["questions"]
               if q.get("reference") and q.get("source", spec["source"]) == "sqlserver_trades"]
    admin = sample_db_admin()
    expected = [sorted(repr(tuple(r)) for r in admin.cursor().execute(sql).fetchall()) for sql in queries]
    admin.close()
    monkeypatch.delenv("MSSQL_SA_PASSWORD")
    got = [sorted(repr(r) for r in evals.sample_reference(sql, "sqlserver_trades")) for sql in queries]
    assert got == expected

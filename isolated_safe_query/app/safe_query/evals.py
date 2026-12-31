"""Correctness tests (evals, architecture section 32): the test questions, their known
right answers, and the score, for the whole flow and for each agent.

Run: python -m safe_query.evals   (also run by the tests). Results are kept as evidence.
"""
from __future__ import annotations

import datetime as dt
import decimal
import json
import os
import time
from collections import Counter
from pathlib import Path

import yaml

from psycopg.types.json import Jsonb

from . import agents, audit, config, connectors, flow, runner, store
from .guardrails import sql_guard
from .contract import AskRequest

QUESTIONS = Path(__file__).resolve().parent.parent / "evals" / "questions.yaml"
REPORTS = Path(os.environ.get("REPORTS_DIR", "/reports"))


def _norm(v) -> str:
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, (int, float, decimal.Decimal)):
        return f"{round(float(v), 2):.2f}"
    if isinstance(v, str):
        try:
            return f"{round(float(v), 2):.2f}"
        except ValueError:
            return v.strip().upper()
    return str(v)


def matches(expected: list[tuple], got: list[dict]) -> bool:
    """Same number of rows, and each expected row's values all appear in one result row.
    Column names, column order, row order and extra helpful columns don't matter."""
    if len(expected) != len(got):
        return False
    left = [Counter(_norm(v) for v in (row.values() if isinstance(row, dict) else row)) for row in got]
    for row in expected:
        want = Counter(_norm(v) for v in row)
        hit = next((i for i, have in enumerate(left) if not (want - have)), None)
        if hit is None:
            return False
        left.pop(hit)
    return True


PASS_MARK = 0.9  # below this share of right answers, the run fails (my call)


def run(reference_runner, only: list[int] | None = None, asked_by: str = "command line") -> dict:
    """reference_runner(sql, source) -> list of tuples, run directly on that sample database."""
    started_at = dt.datetime.now(dt.timezone.utc)
    spec = yaml.safe_load(QUESTIONS.read_text(encoding="utf-8"))
    agent, source = spec["agent"], spec["source"]
    results = []
    questions = [dict(q, agent=agent, source=q.get("source", source)) for q in spec["questions"]]
    for row in _reported_mistakes():
        questions.append({"id": f"r{row['question_id']}", "kind": "reported mistake", "question": row["question"],
                          "reference": row["reference_query"], "agent": row["agent"], "source": row["source"]})
    for q in questions:
        if only and q["id"] not in only:
            continue
        job_id = runner.new_job_id()
        t = time.time()
        out = flow.ask(q["agent"], AskRequest(question=q["question"], why="evaluation: test question"), q["source"],
                       job_id)
        seconds = round(time.time() - t, 1)
        if q.get("ask_back"):
            right = out.status == "need_more_info"
        else:
            right = out.status == "answered" and matches(reference_runner(q["reference"], q["source"]), out.rows)
        steps = store.query("SELECT step, actor, try_number, decision, detail FROM step_events WHERE job_id = %s "
                            "ORDER BY event_id", (job_id,))
        found = next((s["detail"].get("tables", []) for s in steps
                      if s["step"] == 1 and s["actor"] == "Context finder" and s["detail"]), [])
        results.append({
            "id": q["id"], "kind": q["kind"], "question": q["question"], "source": q["source"], "right": right,
            "status": out.status,
            "reason_code": out.reason_code, "query": out.query, "seconds": seconds, "job_id": job_id,
            "tries": max([s["try_number"] for s in steps if s["step"] == 2] or [0]),
            "context_finder_right": (set(q.get("tables", [])) <= {t_.upper() for t_ in found}) if q.get("tables")
            else None,
            "writer_first_try_passed_guardrails": next((s["decision"] == "yes" for s in steps
                                                        if s["step"] == 3 and s["try_number"] == 1), None),
            "query_checker_said_yes": [s["decision"] == "yes" for s in steps if s["step"] == 4],
            "result_checker_said_yes": [s["decision"] == "yes" for s in steps if s["step"] == 7],
        })
        _langfuse_score(job_id, right)
    report = _score(results, keep=only is None)  # a part run is not the score
    if only is None:
        save_run(report, started_at, asked_by)
    return report


def save_run(report: dict, started_at: dt.datetime, asked_by: str) -> int:
    """Keeps one full run, so quality can be seen over time. Queries and questions are hidden as in every record."""
    run_id = store.one(
        "INSERT INTO test_runs (started_at, model, instructions, right_count, total, per_agent, asked_by) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING run_id",
        (started_at, report["model"], Jsonb(report["instructions"]), report["right"], report["total"],
         Jsonb(report["per_agent"]), asked_by))["run_id"]
    for case in report["results"]:
        source = case.get("source")
        dialect = connectors.get(source).dialect if source in config.sources() else "tsql"
        store.execute(
            "INSERT INTO test_run_cases (run_id, case_id, question, kind, is_right, status, reason_code, query, "
            "job_id, seconds) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (run_id, str(case["id"]), audit.hide(case["question"]), case["kind"], case["right"], case["status"],
             case["reason_code"], sql_guard.redact_sql(case["query"], dialect) if case["query"] else None,
             case["job_id"], case["seconds"]))
    return run_id


def runs(limit: int = 30) -> list[dict]:
    return store.query("SELECT * FROM test_runs ORDER BY run_id DESC LIMIT %s", (limit,))


def cases(run_id: int) -> list[dict]:
    return store.query("SELECT * FROM test_run_cases WHERE run_id = %s ORDER BY is_right, case_id", (run_id,))


def _reported_mistakes() -> list[dict]:
    """Every confirmed wrong answer joins the list (section 19)."""
    try:
        return store.query("SELECT DISTINCT ON (source, question) * FROM test_questions "
                           "ORDER BY source, question, question_id DESC")
    except Exception:
        return []


def _rate(values: list) -> float | None:
    values = [v for v in values if v is not None]
    return round(sum(1 for v in values if v) / len(values), 3) if values else None


def _score(results: list[dict], keep: bool = True) -> dict:
    flat = lambda key: [v for r in results for v in r[key]]  # noqa: E731
    report = {
        "when": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "model": os.environ.get("AI_MODEL", "qwen3:8b"),
        "instructions": {a: agents.instructions(a)[0] for a in
                         ("context_finder", "query_writer", "query_checker", "result_checker")},
        "score": f"{sum(r['right'] for r in results)} of {len(results)}",
        "right": sum(r["right"] for r in results), "total": len(results),
        "by_kind": {k: f"{sum(r['right'] for r in results if r['kind'] == k)} of "
                       f"{sum(1 for r in results if r['kind'] == k)}" for k in sorted({r['kind'] for r in results})},
        "per_agent": {
            "context_finder_tables_right": _rate([r["context_finder_right"] for r in results]),
            "query_writer_first_try_passed_guardrails": _rate([r["writer_first_try_passed_guardrails"]
                                                               for r in results]),
            "query_checker_yes_rate": _rate(flat("query_checker_said_yes")),
            "result_checker_yes_rate": _rate(flat("result_checker_said_yes")),
        },
        "seconds_total": round(sum(r["seconds"] for r in results), 1),
        "results": results,
    }
    if not keep:
        return report
    try:
        REPORTS.mkdir(parents=True, exist_ok=True)
        (REPORTS / "eval_latest.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
        with (REPORTS / "eval_history.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({k: v for k, v in report.items() if k != "results"}, default=str) + "\n")
    except OSError:
        pass
    return report


def _langfuse_score(job_id: str, right: bool) -> None:
    if not os.environ.get("LANGFUSE_PUBLIC_KEY"):
        return
    try:
        from langfuse import get_client

        get_client().create_score(name="eval_right", value=1.0 if right else 0.0, session_id=job_id,
                                  data_type="NUMERIC")
    except Exception:
        pass


def sample_reference(sql: str, source: str) -> list[tuple]:
    """The known right answer, asked of the made-up sample database directly."""
    if source == "oracle_trades":
        import oracledb

        with oracledb.connect(user="sq_reader", password=os.environ["SQ_ORACLE_READER_PASSWORD"],
                              dsn="sample-oracle:1521/FREEPDB1") as conn:
            return [tuple(r) for r in conn.cursor().execute(sql).fetchall()]
    import pyodbc

    conn = pyodbc.connect(  # the read-only login is enough: the front door runs the tests without the admin password
        "DRIVER={ODBC Driver 18 for SQL Server};SERVER=sample-sqlserver,1433;DATABASE=TradesDB;"
        f"UID=sq_reader;PWD={os.environ['SQ_READER_PASSWORD']};TrustServerCertificate=yes")
    try:
        return [tuple(r) for r in conn.cursor().execute(sql).fetchall()]
    finally:
        conn.close()


if __name__ == "__main__":
    rep = run(sample_reference)
    print(json.dumps({k: v for k, v in rep.items() if k != "results"}, indent=1))
    for r in rep["results"]:
        print(("RIGHT " if r["right"] else "WRONG ") + f"{r['id']:>2} {r['status']:<15} {r['reason_code'] or ''} "
              f"{r['question']}\n      {r['query']}")
    if rep["right"] < PASS_MARK * rep["total"]:
        raise SystemExit(f"below the pass mark: {rep['score']}")

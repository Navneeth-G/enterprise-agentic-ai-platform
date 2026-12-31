"""The record of every agent call (SAFE_QUERY_REDESIGN_PLAN.md, task 1). No rows and no private values."""
import json

import pytest
from langchain_core.messages import AIMessage

from conftest import pg_admin
from safe_query import agents, records, runner, store


def fake_model(monkeypatch, content=None, error=None):
    class Fake:
        def bind(self, **kwargs):
            return self

        def invoke(self, messages, config=None):
            if error:
                raise error
            return AIMessage(content=content, usage_metadata={"input_tokens": 11, "output_tokens": 7,
                                                              "total_tokens": 18})

    monkeypatch.setattr(agents, "model", lambda think=False: Fake())


def rows_of(job_id):
    return store.query("SELECT * FROM agent_calls WHERE job_id = %s ORDER BY call_id", (job_id,))


def test_a_call_is_recorded_with_time_and_tokens(monkeypatch):
    fake_model(monkeypatch, '{"summary": "hello back"}')
    job = runner.new_job_id()
    agents.ask("explainer", agents.Summary, job, note="hello")
    [row] = rows_of(job)
    assert (row["agent"], row["outcome"], row["input_tokens"], row["output_tokens"]) == ("explainer", "ok", 11, 7)
    assert row["duration_ms"] >= 0 and row["instructions_version"] and row["model"]
    assert row["answered"] == {"summary": "hello back"}
    assert records.calls_for(job)[0]["call_id"] == row["call_id"]


def test_result_rows_are_never_recorded(monkeypatch):
    fake_model(monkeypatch, '{"makes_sense": true, "reason": "one desk"}')
    job = runner.new_job_id()
    agents.ask("result_checker", agents.ResultVerdict, job, request="which desks?",
               masked_result={"columns": ["desk"], "rows": [{"desk": "ZZ-SECRET-ROW"}]})
    [row] = rows_of(job)
    assert row["given"]["masked_result"] == {"columns": ["desk"], "rows": "1 rows, not shown"}
    assert "ZZ-SECRET-ROW" not in json.dumps(row, default=str)


def test_a_summary_made_from_rows_is_not_kept(monkeypatch):
    fake_model(monkeypatch, '{"summary": "ZZ-SECRET-ROW is the only desk"}')
    job = runner.new_job_id()
    agents.ask("explainer", agents.Summary, job, masked_result={"rows": [{"desk": "ZZ-SECRET-ROW"}]})
    [row] = rows_of(job)
    assert row["answered"] == {"summary": "not shown: it describes the rows"}
    assert "ZZ-SECRET-ROW" not in json.dumps(row, default=str)


def test_private_values_and_query_text_values_are_hidden(monkeypatch, private_values):
    email = sorted(v for v in private_values if "@" in v)[0]
    fake_model(monkeypatch, json.dumps({"query": "SELECT 1 FROM dbo.CLIENTS WHERE client_name = 'Zzq Qzz'"}))
    job = runner.new_job_id()
    agents.ask("query_writer", agents.WrittenQuery, job, request=f"find the client with email {email}",
               context={"dialect": "tsql", "tables": [{"table": "dbo.CLIENTS"}]},
               a_check_said_no={"your_last_query": "SELECT 1 WHERE desk = 'Zzq Qzz'"})
    [row] = rows_of(job)
    whole = json.dumps(row, default=str)
    assert email not in whole and "Zzq Qzz" not in whole
    assert "dbo.CLIENTS" in row["answered"]["query"]
    assert row["given"]["context"]["tables"][0]["table"] == "dbo.CLIENTS"


def test_a_private_value_written_where_a_table_name_belongs_is_hidden(monkeypatch, private_values):
    """Table and column names are kept as they are, but only when they look like names."""
    email = sorted(v for v in private_values if "@" in v)[0]
    fake_model(monkeypatch, json.dumps({"tables": ["dbo.TRADES", email], "joins": [], "notes": []}))
    job = runner.new_job_id()
    agents.ask("context_finder", agents.ContextChoice, job, request="trades", columns=["client_name", email])
    [row] = rows_of(job)
    assert email not in json.dumps(row, default=str)
    assert row["answered"]["tables"][0] == "dbo.TRADES" and row["given"]["columns"][0] == "client_name"


def test_an_unusable_answer_is_recorded_as_unusable(monkeypatch):
    fake_model(monkeypatch, "I would rather not")
    job = runner.new_job_id()
    with pytest.raises(agents.AgentAnswerUnusable):
        agents.ask("explainer", agents.Summary, job, note="hello")
    [row] = rows_of(job)
    assert (row["outcome"], row["input_tokens"]) == ("unusable", 11)


def test_a_model_that_is_down_is_recorded_as_unavailable(monkeypatch):
    fake_model(monkeypatch, error=ConnectionError("no model"))
    job = runner.new_job_id()
    with pytest.raises(agents.ModelUnavailable):
        agents.ask("explainer", agents.Summary, job, note="hello")
    [row] = rows_of(job)
    assert (row["outcome"], row["answered"]) == ("unavailable", {"error": "ConnectionError"})


def test_a_recording_failure_never_stops_the_request(monkeypatch):
    fake_model(monkeypatch, '{"summary": "still answered"}')

    def broken(*a, **k):
        raise RuntimeError("the records table is away")

    monkeypatch.setattr(store, "execute", broken)
    out, _ = agents.ask("explainer", agents.Summary, runner.new_job_id(), note="hello")
    assert out.summary == "still answered"


def test_records_older_than_90_days_are_dropped():
    old, new = runner.new_job_id(), runner.new_job_id()
    with pg_admin() as conn:
        for job, days in ((old, 91), (new, 1)):
            conn.execute("INSERT INTO safe_query.agent_calls (job_id, agent, model, started_at, duration_ms, outcome, "
                         "given, created_at) VALUES (%s, 'explainer', 'm', now(), 1, 'ok', '{}', "
                         "now() - make_interval(days => %s))", (job, days))
    assert records.drop_old() >= 1
    assert not rows_of(old) and len(rows_of(new)) == 1

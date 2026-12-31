"""The gaps found in the review, fixed (SAFE_QUERY_FIX_PLAN.md, tasks 1 to 5)."""
import json
import uuid

import pytest

from conftest import SOURCE, pg_admin
from safe_query import agents, catalog, flow, label_helper, runner, stops, store
from safe_query.contract import AskRequest


def ask(question, agent="test-agent", tables=None):
    job = runner.new_job_id()
    return flow.ask(agent, AskRequest(question=question, why="testing the fixes", tables=tables or []), SOURCE, job)


def steps_of(job_id):
    return store.query("SELECT step, actor, decision, reason, detail FROM step_events WHERE job_id = %s "
                       "ORDER BY event_id", (job_id,))


def fake_agents(monkeypatch, context):
    """context: the Context finder's answer, or an error it raises. The Query writer only asks back."""
    def fake(agent, shape, job_id, parent=None, think=False, **parts):
        if agent == "context_finder":
            if isinstance(context, Exception):
                raise context
            return context, "fake"
        assert agent == "query_writer", agent
        return agents.WrittenQuery(ask_back="the writer was reached"), "fake"

    monkeypatch.setattr(agents, "ask", fake)


# --- task 1: ask back instead of guessing --------------------------------------------------------
def test_no_matching_table_is_asked_back(monkeypatch):
    fake_agents(monkeypatch, agents.ContextChoice(tables=[], unclear="Which data do you mean?"))
    out = ask("How is it going?")
    assert out.status == "need_more_info" and out.clarify == "Which data do you mean?"
    assert {s["step"] for s in steps_of(out.job_id)} == {1}


def test_a_made_up_table_is_asked_back(monkeypatch):
    fake_agents(monkeypatch, agents.ContextChoice(tables=["dbo.NOT_THERE"]))
    out = ask("How many widgets are there?")
    assert out.status == "need_more_info" and out.clarify == flow.NO_TABLE_QUESTION
    assert {s["step"] for s in steps_of(out.job_id)} == {1}


def test_a_named_table_outside_the_role_is_refused(monkeypatch):
    fake_agents(monkeypatch, agents.ContextChoice())
    out = ask("How many trades are there?", agent="desks-only-agent", tables=["dbo.TRADES"])
    assert out.status == "refused" and out.reason_code == "TABLE_NOT_ALLOWED"  # it named one: say no, don't ask which
    assert {s["step"] for s in steps_of(out.job_id)} == {1}


def test_an_unusable_answer_with_a_small_role_uses_every_table(monkeypatch):
    fake_agents(monkeypatch, agents.AgentAnswerUnusable("not the right shape"))
    out = ask("How many trades are there?")
    assert out.clarify == "the writer was reached"
    context = [s for s in steps_of(out.job_id) if s["actor"] == "Context finder"][0]
    assert context["decision"] == "yes" and "every table of this role (3)" in context["reason"]
    assert len(context["detail"]["tables"]) == 3


# --- task 2: find examples by meaning ------------------------------------------------------------
EXAMPLE_QUESTION = "How many trades did the FX desk make in 2024?"


@pytest.fixture
def example():
    store.execute("INSERT INTO verified_examples (source, question, query, origin, approved_by) "
                  "VALUES (%s,%s,%s,'approved','tests@example.com')",
                  (SOURCE, EXAMPLE_QUESTION, "SELECT COUNT(*) FROM dbo.TRADES WHERE desk_code = 'FX'"))
    yield
    with pg_admin() as conn:
        conn.execute("DELETE FROM safe_query.verified_examples WHERE approved_by = 'tests@example.com'")


def test_other_words_still_find_the_example(example):
    # no word in common with the example
    found = flow._examples(SOURCE, "Count of foreign exchange deals booked during calendar year twenty twenty-four")
    assert EXAMPLE_QUESTION in [e["question"] for e in found]


def test_an_unrelated_question_gets_no_example(example):
    # many words in common, nothing to do with it
    found = flow._examples(SOURCE, "What did the canteen make for lunch in the building?")
    assert EXAMPLE_QUESTION not in [e["question"] for e in found]


def test_without_the_search_model_there_are_no_examples_and_no_error(example, monkeypatch):
    from safe_query import search

    def no_model(*args, **kwargs):
        raise agents.ModelUnavailable("no search model")

    monkeypatch.setattr(search, "embed", no_model)
    assert flow._examples(SOURCE, "How many desks are there?") == []


# --- task 3: read only the closest tables when the list is long ----------------------------------
def entry(name, purpose):
    return {"table": name, "purpose": purpose, "one_row_is": None, "columns": ["id", "name", "note"]}


SMALL = [entry("dbo.TRADES", "Every trade the company made"), entry("dbo.CLIENTS", "The clients who trade"),
         {"joins": ["dbo.TRADES.client_id = dbo.CLIENTS.client_id"]}]
FILLER = ["canteen menu", "car park permit", "office plant", "printer toner", "training course"]
LONG = SMALL[:2] + [entry(f"dbo.FILLER_{i}", f"A made-up list of {FILLER[i % 5]} records") for i in range(300)] + SMALL[2:]


def test_a_short_list_is_left_alone():
    assert catalog.fit_to_budget("anything", SMALL) == SMALL


def test_a_long_list_keeps_the_right_table_and_its_join():
    out = catalog.fit_to_budget("How many trades did each client make?", LONG, budget_chars=4000)
    assert {"dbo.TRADES", "dbo.CLIENTS"} <= {e.get("table") for e in out}
    assert out[-1] == SMALL[2]
    assert len(json.dumps(out)) <= 4000


def test_one_very_wide_table_is_still_read():
    huge = {"table": "dbo.HUGE", "purpose": "Wide", "one_row_is": None, "columns": [f"c{i}" for i in range(500)]}
    assert [e["table"] for e in catalog.fit_to_budget("x", [huge], budget_chars=1000)] == ["dbo.HUGE"]


# --- task 4: the Label helper runs by itself -----------------------------------------------------
@pytest.fixture
def unclear(monkeypatch):
    """Two new made-up columns nobody has labelled, and a helper that only writes its suggestion."""
    columns = [f"MADE_UP_{uuid.uuid4().hex[:8].upper()}" for _ in range(2)]
    calls = []

    def suggest(source, table, column):
        calls.append(column)
        row = store.one(
            "INSERT INTO label_suggestions (source, schema_name, table_name, column_name, suggested_label, why, "
            "profile, instructions) VALUES (%s,'DBO','TRADES',%s,'safe','made up for a test','{}'::jsonb,'test') "
            "RETURNING suggestion_id", (source, column))
        return {"suggestion_id": row["suggestion_id"], "column": column}

    monkeypatch.setattr(label_helper, "unclear_columns",
                        lambda source: [("DBO", "TRADES", c) for c in columns] if source == SOURCE else [])
    monkeypatch.setattr(label_helper, "suggest", suggest)
    yield columns, calls
    for s in label_helper.waiting(SOURCE):
        if s["column_name"].startswith("MADE_UP_"):
            label_helper.decide(s["suggestion_id"], "olga.owner@example.com", "turned_down", why="test")


def test_a_round_asks_once_and_never_again_after_turn_down(unclear):
    columns, calls = unclear
    made = label_helper.label_round()
    assert [m["column"] for m in made] == columns
    assert label_helper.label_round() == []          # they are waiting for a person
    for m in made:
        label_helper.decide(m["suggestion_id"], "olga.owner@example.com", "turned_down", why="test")
    assert label_helper.label_round() == []          # turned down: never asked again
    assert calls == columns


def test_a_round_stops_at_its_limit(unclear):
    columns, calls = unclear
    assert len(label_helper.label_round(max_columns=1)) == 1 and calls == columns[:1]


def test_a_round_does_nothing_while_everything_is_stopped(unclear, monkeypatch):
    monkeypatch.setattr(stops, "everything_stopped", lambda: {"who": "tom.techlead", "why": "test"})
    assert label_helper.label_round() == [] and unclear[1] == []


def test_a_round_ends_quietly_without_the_model(unclear, monkeypatch):
    calls = []

    def no_model(source, table, column):
        calls.append(column)
        raise agents.ModelUnavailable("no model")

    monkeypatch.setattr(label_helper, "suggest", no_model)
    assert label_helper.label_round() == [] and len(calls) == 1


def test_the_same_example_is_given_once(example):
    store.execute("INSERT INTO verified_examples (source, question, query, origin, approved_by) "
                  "SELECT source, question, query, origin, approved_by FROM verified_examples "
                  "WHERE approved_by = 'tests@example.com'")
    found = flow._examples(SOURCE, EXAMPLE_QUESTION)
    assert found and len(found) == len({(e["question"], e["query"]) for e in found})


# --- task 6: better tests ------------------------------------------------------------------------
def test_each_question_runs_on_its_own_source():
    from safe_query import evals
    from test_m6_agents import reference

    latest = evals.REPORTS / "eval_latest.json"
    before = latest.read_text(encoding="utf-8") if latest.exists() else None
    seen = []
    report = evals.run(lambda sql, source: seen.append(source) or reference(sql, source), only=[21])
    assert seen == ["oracle_trades"] and report["results"][0]["right"], report["results"]
    assert (latest.read_text(encoding="utf-8") if latest.exists() else None) == before  # a part run isn't the score

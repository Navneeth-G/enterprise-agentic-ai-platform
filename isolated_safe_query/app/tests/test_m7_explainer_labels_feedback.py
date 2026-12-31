"""Milestone 7: the Explainer, the Label helper, and the feedback loop.

Done when: answers come with a summary, a reported mistake becomes an example and a test,
and the Label helper's suggestions wait for a person.
"""
import json

import pytest

from conftest import SOURCE, finished
from safe_query import catalog, evals, feedback, flow, label_helper, labels, service, store
from safe_query.contract import AskRequest
from safe_query.reasons import Refused
from safe_query.signin import Identity

AGENT = Identity("agent", "test-agent")
WHY = "testing milestone 7"


def no_private(obj, private_values):
    text = json.dumps(obj, default=str)
    for secret in private_values:
        assert secret not in text, f"private value leaked: {secret}"


# --- the Explainer ---------------------------------------------------------------------------
def test_answers_come_with_a_summary(private_values):
    out = finished(AGENT, service.ask(AGENT, AskRequest(question="How many trades did each desk make in 2025?", why=WHY, source=SOURCE)))
    assert out.status == "answered", (out.reason_code, out.reason)
    assert out.summary and len(out.summary) > 10
    steps = store.query("SELECT actor FROM step_events WHERE job_id = %s AND step = 7", (out.job_id,))
    assert {"Result checker", "Explainer"} <= {s["actor"] for s in steps}
    no_private(out.model_dump(), private_values)


def test_a_summary_never_shows_hidden_values(private_values):
    out = finished(AGENT, service.ask(AGENT, AskRequest(question="Show the names and emails of 3 clients.", why=WHY, source=SOURCE)))
    no_private(out.model_dump(), private_values)


def test_a_template_can_ask_for_a_summary():
    out = service.ask(Identity("agent", "knowledge-base-agent"),
                      AskRequest(template="describe_table", values={"table": "dbo.DESKS"}, why=WHY, source=SOURCE,
                                 want_summary=True))
    assert out.status == "answered" and out.summary
    plain = service.ask(Identity("agent", "knowledge-base-agent"),
                        AskRequest(template="describe_table", values={"table": "dbo.DESKS"}, why=WHY, source=SOURCE))
    assert plain.summary is None  # templates use no agents unless a summary is wanted


# --- the Label helper ------------------------------------------------------------------------
def _notes_label():
    labels.forget_cache()
    return labels.label_function(SOURCE)("DBO", "TRADES", "notes")


def test_the_label_helper_suggests_and_a_person_confirms(private_values):
    assert _notes_label() == "not_sure"
    s = label_helper.suggest(SOURCE, "dbo.TRADES", "notes")
    assert s["status"] == "waiting for a person" and s["label"] in ("private", "safe", "not_sure")
    saved = store.one("SELECT * FROM label_suggestions WHERE suggestion_id = %s", (s["suggestion_id"],))
    assert not set(saved["profile"]) & {"values", "smallest", "largest"}  # a summary, never values
    no_private(saved, private_values)
    assert _notes_label() == "not_sure"  # nothing changes until a person decides
    assert s["suggestion_id"] in [w["suggestion_id"] for w in label_helper.waiting(SOURCE)]
    try:
        label_helper.decide(s["suggestion_id"], "olga.owner@example.com", "confirmed", "private", "has phones")
        assert _notes_label() == "private"
        with pytest.raises(Refused):
            label_helper.decide(s["suggestion_id"], "olga.owner@example.com", "confirmed")
    finally:
        labels.set_label(SOURCE, "dbo.TRADES", "notes", "not_sure", "person", confirmed_by="test reset")
        labels.forget_cache()
    assert _notes_label() == "not_sure"


def test_a_turned_down_suggestion_changes_nothing():
    s = label_helper.suggest(SOURCE, "dbo.TRADES", "notes")
    label_helper.decide(s["suggestion_id"], "olga.owner@example.com", "turned_down", why="keep it not sure")
    assert _notes_label() == "not_sure"
    assert s["suggestion_id"] not in [w["suggestion_id"] for w in label_helper.waiting(SOURCE)]


def test_old_suggestions_can_not_be_changed():
    from conftest import pg_app

    with pg_app() as conn, pytest.raises(Exception):
        conn.execute("UPDATE label_suggestions SET suggested_label = 'safe'")


# --- the feedback loop -------------------------------------------------------------------------
QUESTION = "How many trades did the FX desk make in 2024?"
RIGHT = ("SELECT COUNT(*) AS trades FROM dbo.TRADES WHERE desk_code = 'FX' "
         "AND trade_date >= '2024-01-01' AND trade_date < '2025-01-01'")


def test_a_reported_mistake_becomes_an_example_a_test_and_a_catalog_fix():
    out = finished(AGENT, service.ask(AGENT, AskRequest(question=QUESTION, why=WHY, source=SOURCE)))
    rep = service.report(AGENT, out.job_id, "it should count every trade, cancelled ones too")
    assert rep["status"] == "open"
    assert service.report_status(AGENT, rep["feedback_id"])["status"] == "open"
    assert rep["feedback_id"] in [r["feedback_id"] for r in feedback.open_reports()]

    done = feedback.confirm(rep["feedback_id"], "olga.owner@example.com", RIGHT, "confirmed by the data owner",
                            {"table": "dbo.TRADES", "column": "status",
                             "meaning": "DONE or CANCELLED. A trade counts in totals whatever its status, "
                                        "unless the request says otherwise."})
    assert done["status"] == "confirmed"
    ex = store.one("SELECT * FROM verified_examples WHERE example_id = %s", (done["example_id"],))
    assert ex["question"] == QUESTION and ex["origin"] == "corrected mistake" and ex["query"] == RIGHT
    test = store.one("SELECT * FROM test_questions WHERE question_id = %s", (done["test_question_id"],))
    assert test["reference_query"] == RIGHT
    meaning = catalog.load(SOURCE)["tables"]["dbo.TRADES"]["columns"]["status"]["meaning"]
    assert "whatever its status" in meaning

    # the reporter is told, the Query writer gets the example next time, and the test list has it
    told = service.report_status(AGENT, rep["feedback_id"])
    assert told["status"] == "confirmed" and told["decided_by"] == "olga.owner@example.com"
    assert any(e["query"] == RIGHT for e in flow._examples(SOURCE, QUESTION))
    assert any(r["question"] == QUESTION for r in evals._reported_mistakes())
    with pytest.raises(Refused):
        feedback.confirm(rep["feedback_id"], "olga.owner@example.com", RIGHT, "again")


def test_a_report_can_be_turned_down_with_the_reason():
    out = finished(AGENT, service.ask(AGENT, AskRequest(question="How many desks are there?", why=WHY, source=SOURCE)))
    rep = service.report(AGENT, out.job_id, "I think there are five")
    feedback.turn_down(rep["feedback_id"], "olga.owner@example.com", "There are four desks.")
    told = service.report_status(AGENT, rep["feedback_id"])
    assert told["status"] == "turned_down" and told["reason"] == "There are four desks."


def test_a_right_query_must_pass_the_guardrails_too():
    out = finished(AGENT, service.ask(AGENT, AskRequest(question="How many clients are there?", why=WHY, source=SOURCE)))
    rep = service.report(AGENT, out.job_id, "wrong")
    with pytest.raises(Refused) as no:
        feedback.confirm(rep["feedback_id"], "olga.owner@example.com", "DELETE FROM dbo.CLIENTS", "bad fix")
    assert no.value.code == "NOT_READ_ONLY"


def test_an_agent_can_not_read_another_agents_report():
    out = finished(AGENT, service.ask(AGENT, AskRequest(question="How many desks are there?", why=WHY, source=SOURCE)))
    rep = service.report(AGENT, out.job_id, "checking privacy of reports")
    other = service.report_status(Identity("agent", "desks-only-agent"), rep["feedback_id"])
    assert other["status"] == "refused"

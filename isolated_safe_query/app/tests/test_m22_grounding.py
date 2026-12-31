"""The Explainer's words are checked by a fixed rule: every figure in them must be one it was given,
and a story of a request must say who asked. A small model on its own invents both."""
import json
from types import SimpleNamespace

from safe_query import agents, changes, flow, runner, store
from safe_query.dashboard import data
from test_m16_screens import template_job
from test_m19_records import fake_model

INVENTED = "The EQ desk made 1,250 trades in 2025, the FX desk made 980 trades and the Risk desk made 450."


def says(monkeypatch, text):
    fake_model(monkeypatch, json.dumps({"summary": text}))


def summary_of(monkeypatch, text, rows):
    says(monkeypatch, text)
    return flow.summarize(runner.new_job_id(), "How many trades did each desk make in 2025?",
                          "SELECT desk_code, COUNT(*) AS trades FROM dbo.TRADES "
                          "WHERE trade_date >= '2025-01-01' GROUP BY desk_code",
                          ["desk_code", "trades"], rows)


ROWS = [{"desk_code": "FI", "trades": 2500}, {"desk_code": "EQ", "trades": 2493}]


def test_a_summary_with_figures_from_the_result_is_kept(monkeypatch):
    text = "In 2025 the FI desk made 2,500 trades and the EQ desk 2,493, from 2025-01-01 on: 2 desks."
    assert summary_of(monkeypatch, text, ROWS) == text


def test_a_summary_with_a_made_up_figure_is_left_out(monkeypatch):
    assert summary_of(monkeypatch, INVENTED, ROWS) is None


def test_a_rounded_figure_is_not_made_up(monkeypatch):
    text = "The average price was 12.35."
    assert summary_of(monkeypatch, text, [{"average_price": 12.345678}]) == text


def description(monkeypatch, text):
    says(monkeypatch, text)
    cc = SimpleNamespace(kind="update", table="DBO.DESK_TARGETS")
    return changes._describe(runner.new_job_id(), "Set the FX target to 130",
                             "UPDATE dbo.DESK_TARGETS SET target_trades = 130 WHERE desk_code = ?", cc, 1, True)


def test_approvers_never_read_a_made_up_figure(monkeypatch):
    assert description(monkeypatch, "This will change 14 rows of DESK_TARGETS.") == \
        "This will change 1 row in DBO.DESK_TARGETS."
    good = "This will change the target of 1 row in DESK_TARGETS to 130 trades."
    assert description(monkeypatch, good) == good


def test_a_story_with_a_made_up_figure_is_written_by_the_fixed_rule(monkeypatch):
    job_id = template_job()
    says(monkeypatch, "knowledge-base-agent asked about desks. The EQ desk made 1,250 trades.")
    out = data.story(job_id)
    assert out["by"] == "fixed rule" and "1,250" not in out["text"] and "knowledge-base-agent" in out["text"]


def test_a_story_that_answers_instead_of_telling_is_written_by_the_fixed_rule(monkeypatch):
    job_id = template_job()
    says(monkeypatch, "There are several desks in the system.")
    assert data.story(job_id)["by"] == "fixed rule"


def test_a_good_story_is_kept(monkeypatch):
    job_id = template_job()
    text = "knowledge-base-agent asked a ready-made question and Safe Query answered it."
    says(monkeypatch, text)
    assert data.story(job_id) == {"text": text, "by": "Explainer"}


def test_a_story_written_by_older_instructions_is_written_again(monkeypatch):
    job_id = template_job()
    last = max([e["event_id"] for e in data.job(job_id)["events"]] or [0])
    store.execute("INSERT INTO story_explanations (job_id, last_event_id, explanation, written_by, instructions) "
                  "VALUES (%s, %s, %s, 'Explainer', 'explainer v1')", (job_id, last, "an old made-up story"))

    def no_model(*args, **kwargs):
        raise agents.ModelUnavailable("no model")

    monkeypatch.setattr(agents, "ask", no_model)
    first = data.story(job_id)
    assert first["text"] != "an old made-up story"
    assert data.story(job_id) == first  # and the new one is kept

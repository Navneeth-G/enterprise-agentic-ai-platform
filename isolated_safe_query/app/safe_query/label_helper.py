"""Finding out which columns are private (architecture section 18).

1. Names first (labels.name_looks_private). 2. Fixed rules check the values (the column
profile). 3. The Label helper agent suggests a label from the summary only. 4. A person
confirms. 5. The label is saved. Until a person confirms, nothing changes.
"""
from __future__ import annotations

import logging
import threading

from . import agents, audit, config, connectors, labels, limits, runner, stops, store, templates
from .reasons import Refused

log = logging.getLogger("safe_query.label_helper")
HELPER = "label-helper"          # Safe Query's own identity for reading profiles
FIRST_ROUND_AFTER_S = 60         # let the models load before the first round
NEVER_SHOWN = ("values", "smallest", "largest")


def unclear_columns(source: str) -> list[tuple[str, str, str]]:
    """Columns whose label is 'not sure' (no confirmed label yet), as (schema, table, column)."""
    label_of = labels.label_function(source)
    out = []
    for sch, tables in connectors.get(source).schema().items():
        for tab, cols in tables.items():
            for col in cols:
                if label_of(sch, tab, col) == "not_sure":
                    out.append((sch, tab, col))
    return out


def suggest(source: str, table: str, column: str) -> dict:
    """Profile one column, ask the Label helper, and keep its suggestion waiting for a person."""
    job_id = runner.new_job_id()
    prof = templates.run(HELPER, source, "column_profile", {"table": table, "column": column}, job_id=job_id,
                         why="Label helper: suggest a label for an unclear column")
    if prof.status != "answered" or not prof.rows:
        raise Refused(prof.reason_code or "CHECK_FAILED", prof.reason)
    summary = {k: v for k, v in prof.rows[0].items() if k not in NEVER_SHOWN}  # a summary, never values
    t = runner.now()
    answer, version = agents.ask("label_helper", agents.LabelSuggestion, job_id, column_summary=summary)
    label = answer.label.strip().lower().replace(" ", "_")
    if label not in ("private", "safe", "not_sure"):
        label = "not_sure"
    sch, _, tab = table.upper().partition(".")
    row = store.one(
        "INSERT INTO label_suggestions (source, schema_name, table_name, column_name, suggested_label, why, profile, "
        "instructions) VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb,%s) RETURNING suggestion_id",
        (source, sch, tab, column.upper(), label, audit.hide(answer.why)[:1000], _json(summary), version))
    audit.step(job_id, 1, "label suggestion", "Label helper", t, label, audit.hide(answer.why), 1,
               {"column": f"{table}.{column}", "suggestion_id": row["suggestion_id"]})
    return {"suggestion_id": row["suggestion_id"], "column": f"{sch}.{tab}.{column.upper()}", "label": label,
            "why": answer.why, "status": "waiting for a person"}


def suggest_all(source: str, limit: int | None = None) -> list[dict]:
    """Suggest a label for every unclear column that never had a suggestion. A column a person turned
    down, or confirmed as "not sure", is not asked again."""
    done = {(r["schema_name"], r["table_name"], r["column_name"]) for r in store.query(
        "SELECT schema_name, table_name, column_name FROM label_suggestions WHERE source = %s", (source,))}
    out = []
    for sch, tab, col in unclear_columns(source):
        if limit is not None and len(out) >= limit:
            break
        if (sch.upper(), tab.upper(), col.upper()) in done:
            continue
        stopped = stops.everything_stopped()
        if stopped:
            raise stops.Stopped(f"Everything was stopped by {stopped['who']}")
        try:
            out.append(suggest(source, f"{sch}.{tab}", col))
        except (agents.ModelUnavailable, stops.Stopped):
            raise
        except Refused:
            continue
        except Exception:
            log.exception("no label suggestion for %s.%s.%s", sch, tab, col)
    return out


def label_round(max_columns: int = 20) -> list[dict]:
    """One look at every source. At most max_columns new suggestions, so people can keep up."""
    made: list[dict] = []
    for source in config.sources():
        if len(made) >= max_columns or stops.everything_stopped():
            break
        try:
            made += suggest_all(source, max_columns - len(made))
        except (agents.ModelUnavailable, stops.Stopped) as exc:
            log.warning("the Label helper stopped this round: %s", exc)
            break
        except Exception:
            log.exception("the Label helper could not look at %s", source)
    return made


def loop(stop_event: threading.Event) -> None:
    """Runs inside Safe Query: a first round a minute after the start, then every label_round_every_s."""
    stop_event.wait(FIRST_ROUND_AFTER_S)
    while not stop_event.is_set():
        try:
            label_round()
        except Exception:
            log.exception("the Label helper's round failed")
        stop_event.wait(limits.get("*", "*", "label_round_every_s"))


def start_loop() -> threading.Event:
    stop_event = threading.Event()
    threading.Thread(target=loop, args=(stop_event,), daemon=True, name="sq-label-helper").start()
    return stop_event


def waiting(source: str | None = None) -> list[dict]:
    return store.query(
        "SELECT s.* FROM label_suggestions s WHERE NOT EXISTS "
        "(SELECT 1 FROM label_decisions d WHERE d.suggestion_id = s.suggestion_id) "
        "AND (%s::text IS NULL OR s.source = %s) ORDER BY s.suggestion_id", (source, source))


def decide(suggestion_id: int, by_whom: str, decision: str, label: str | None = None, why: str | None = None) -> dict:
    """A person confirms (optionally with a different label) or turns the suggestion down."""
    if decision not in ("confirmed", "turned_down"):
        raise ValueError(decision)
    s = store.one("SELECT * FROM label_suggestions WHERE suggestion_id = %s", (suggestion_id,))
    if not s:
        raise Refused("UNKNOWN_SUGGESTION")
    if store.one("SELECT 1 FROM label_decisions WHERE suggestion_id = %s", (suggestion_id,)):
        raise Refused("ALREADY_DECIDED")
    final = (label or s["suggested_label"]) if decision == "confirmed" else None
    store.execute("INSERT INTO label_decisions (suggestion_id, decision, label, by_whom, why) VALUES (%s,%s,%s,%s,%s)",
                  (suggestion_id, decision, final, by_whom, audit.hide(why)))
    if final:
        labels.set_label(s["source"], f"{s['schema_name']}.{s['table_name']}", s["column_name"], final, "person",
                         suggested_by="Label helper", confirmed_by=by_whom)
        labels.forget_cache()
    return {"suggestion_id": suggestion_id, "decision": decision, "label": final}


def _json(value) -> str:
    import json

    return json.dumps(value, default=str)

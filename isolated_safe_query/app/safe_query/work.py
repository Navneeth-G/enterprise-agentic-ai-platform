"""Long jobs started from a screen: asked for by the dashboard, done by the front door service.

Fixed rules decide what may be queued. A repeat of a question runs as the same agent,
with every guardrail, and can only read.
"""
from __future__ import annotations

import logging
import threading
from typing import Callable

from psycopg.types.json import Jsonb

from . import runner, store
from .contract import AskRequest
from .reasons import Refused
from .signin import Identity

log = logging.getLogger("safe_query.work")
EVERY_S = 2


def add(kind: str, asked_by: str, detail: dict | None = None, job_id: str | None = None) -> int | None:
    """Queues a job. None when the same one is already waiting or running."""
    row = store.one("INSERT INTO work_requests (kind, job_id, detail, asked_by) VALUES (%s,%s,%s,%s) "
                    "ON CONFLICT DO NOTHING RETURNING request_id", (kind, job_id, Jsonb(detail or {}), asked_by))
    return row["request_id"] if row else None


def waiting(kind: str) -> bool:
    return bool(store.one("SELECT 1 FROM work_requests WHERE kind = %s AND finished_at IS NULL", (kind,)))


# --- ask again --------------------------------------------------------------------------------
def _received(job_id: str) -> dict | None:
    return store.one("SELECT agent, request, template, source FROM audit_log WHERE job_id = %s "
                     "AND event = 'received' ORDER BY audit_id LIMIT 1", (job_id,))


def why_not_again(job_id: str) -> str | None:
    """Why this request can't be asked again, or None when it can."""
    j = store.one("SELECT status FROM query_jobs WHERE job_id = %s", (job_id,))
    r = _received(job_id)
    if not j or not r:
        return "There is no record of what was asked."
    if r["template"] or not r["request"]:
        return "A ready-made query has no question to ask again."
    if j["status"] in ("running", "waiting_for_approval"):
        return "This request has not finished."
    if "***" in r["request"]:
        return "A value in the question is hidden, so asking again would ask something else."
    if r["request"] == "(query typed by hand)":
        return "The query was typed by hand: there is no question to ask again."
    return None


def ask_again(job_id: str, asked_by: str) -> str:
    """Queues the same question again and returns the new request's job number."""
    no = why_not_again(job_id)
    if no:
        raise Refused("CHECK_FAILED", no)
    new = runner.new_job_id()
    if add("ask_again", asked_by, {"from": job_id}, new) is None:
        new = store.one("SELECT job_id FROM work_requests WHERE kind = 'ask_again' AND detail = %s "
                        "AND finished_at IS NULL", (Jsonb({"from": job_id}),))["job_id"]
    return new


def asked_from(job_id: str) -> str | None:
    """The request this one repeats, or None."""
    row = store.one("SELECT detail ->> 'from' AS old FROM work_requests WHERE kind = 'ask_again' AND job_id = %s",
                    (job_id,))
    return row["old"] if row else None


def _ask_again(item: dict) -> None:
    from . import service

    old = item["detail"]["from"]
    r = _received(old)
    why = f"asked again by {item['asked_by']}, from {old}"
    service.ask(Identity("agent", r["agent"]), AskRequest(question=r["request"], why=why, source=r["source"]),
                job_id=item["job_id"], read_only=True, own_why=why)  # a repeat never changes data


# --- the test questions -----------------------------------------------------------------------
def _test_run(item: dict) -> None:
    from . import evals

    evals.run(evals.sample_reference, asked_by=item["asked_by"])  # a full run saves itself


HANDLERS: dict[str, Callable[[dict], None]] = {"ask_again": _ask_again, "test_run": _test_run}


# --- doing the work ---------------------------------------------------------------------------
def _take(kind: str | None = None) -> dict | None:
    return store.one(
        "UPDATE work_requests SET started_at = now() WHERE request_id = (SELECT request_id FROM work_requests "
        "WHERE started_at IS NULL AND (%(kind)s::text IS NULL OR kind = %(kind)s) ORDER BY request_id LIMIT 1 "
        "FOR UPDATE SKIP LOCKED) RETURNING *", {"kind": kind})


def _do(item: dict) -> None:
    error = None
    try:
        HANDLERS[item["kind"]](item)
    except Exception as exc:
        log.exception("work %s (%s) failed", item["request_id"], item["kind"])
        error = type(exc).__name__
    store.execute("UPDATE work_requests SET finished_at = now(), error = %s WHERE request_id = %s",
                  (error, item["request_id"]))


def run_one() -> bool:
    """Does the oldest waiting job here and now. False when nothing waits."""
    item = _take()
    if item:
        _do(item)
    return bool(item)


def loop(stop_event: threading.Event) -> None:
    busy: dict[str, threading.Thread] = {}  # one at a time for each kind
    while not stop_event.wait(EVERY_S):
        try:
            for kind in HANDLERS:
                if kind in busy and busy[kind].is_alive():
                    continue
                item = _take(kind)
                if item:
                    busy[kind] = threading.Thread(target=_do, args=(item,), daemon=True, name=f"sq-work-{kind}")
                    busy[kind].start()
        except Exception:
            log.warning("could not look for waiting work", exc_info=True)


def start_loop() -> threading.Event:
    try:  # what a restart cut off is not started again, and no longer blocks a new press
        store.execute("UPDATE work_requests SET finished_at = now(), error = 'cut off by a restart' "
                      "WHERE started_at IS NOT NULL AND finished_at IS NULL")
    except Exception:
        log.warning("could not tidy the waiting work", exc_info=True)
    stop_event = threading.Event()
    threading.Thread(target=loop, args=(stop_event,), daemon=True, name="sq-work").start()
    return stop_event

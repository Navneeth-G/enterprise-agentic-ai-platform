"""The Query Monitor, a fixed rule (architecture section 20).

- Every request runs as a background job. The asker waits at most quick_wait_s (30 seconds);
  after that it gets a job number and carries on.
- While a query runs in the database, its worker looks every second whether it was stopped
  (Stop this request, Stop everything) or ran past its time limit, and then stops it in the
  database itself. So a stop pressed anywhere (dashboard, mail, another worker) is real.
- Every few minutes the Monitor looks at all running jobs: after long_query_mail_s (1 hour)
  it sends one mail to the person responsible for the asking agent, and it picks up jobs
  that a restarted Safe Query left behind (section 28).
- No reply means carry on. After time_limit_s (4 hours) a query is stopped, unless someone
  pressed Continue; each Continue gives one more period, at most MAX_CONTINUES times (my call).
"""
from __future__ import annotations

import concurrent.futures
import datetime as dt
import logging
import os
import socket
import threading
import time
from typing import Callable

from . import access, audit, limits, mail, stops, store

log = logging.getLogger(__name__)

WORKER = f"{socket.gethostname()}-{os.getpid()}"
POLL_S = 1.0                 # how often a running query looks for a stop
HEARTBEAT_S = 10             # how often a job says it is alive
LEFT_BEHIND_AFTER_S = 60     # a job silent this long was left behind by a restart
MAX_CONTINUES = 3            # my call: Continue can be pressed at most 3 times per query
MAX_PICK_UPS = 1             # a job left behind is picked up once; a second restart ends it

_running: dict[str, object] = {}
_lock = threading.Lock()
_pool = concurrent.futures.ThreadPoolExecutor(max_workers=32, thread_name_prefix="sq-job")


# --- running queries ------------------------------------------------------------------------
def register(job_id: str, running_query) -> None:
    with _lock:
        _running[job_id] = running_query


def forget(job_id: str) -> None:
    with _lock:
        _running.pop(job_id, None)


def stop_running(job_id: str, kind: str = "STOPPED") -> bool:
    with _lock:
        rq = _running.get(job_id)
    if rq is None:
        return False
    rq.stop(kind)
    return True


def continues(job_id: str) -> int:
    row = store.one("SELECT count(*) AS n FROM stop_events WHERE scope = 'request' AND job_id = %s "
                    "AND action = 'continue'", (job_id,))
    return min(int(row["n"]), MAX_CONTINUES)


def watch(job_id: str, rq, agent: str, source: str) -> None:
    """Waits for a running query, and stops it in the database when it must stop."""
    register(job_id, rq)
    limit = limits.get(agent, source, "time_limit_s")
    last_beat = 0.0
    try:
        while not rq.wait(POLL_S):
            try:
                if stops.everything_stopped() or stops.request_stopped(job_id):
                    rq.stop("STOPPED")
                    continue
                if time.time() - rq.started_at > limit * (1 + continues(job_id)):
                    rq.stop("TIME_LIMIT")
                    continue
                if time.time() - last_beat > HEARTBEAT_S:
                    heartbeat(job_id)
                    last_beat = time.time()
            except Exception:  # the records being out of reach must not leave a query running for ever
                log.exception("the Query Monitor could not look at %s", job_id)
                if time.time() - rq.started_at > limit:
                    rq.stop("TIME_LIMIT")
    finally:
        forget(job_id)


def hard_time_limit(agent: str, source: str) -> float:
    """What the database driver itself enforces, in case nothing else stops the query."""
    return limits.get(agent, source, "time_limit_s") * (1 + MAX_CONTINUES) + 60


# --- background jobs ---------------------------------------------------------------------------
def heartbeat(job_id: str) -> None:
    store.execute("UPDATE query_jobs SET heartbeat_at = now(), worker = %s WHERE job_id = %s AND status = 'running'",
                  (WORKER, job_id))


def start_job(job_id: str, work: Callable[[], object]) -> concurrent.futures.Future:
    """Runs one request in the background, saying it is alive until it ends."""
    def run():
        done = threading.Event()

        def beat():
            while not done.wait(HEARTBEAT_S):
                try:
                    heartbeat(job_id)
                except Exception:
                    pass

        threading.Thread(target=beat, daemon=True, name=f"sq-beat-{job_id}").start()
        try:
            return work()
        finally:
            done.set()

    return _pool.submit(run)


# --- every few minutes --------------------------------------------------------------------------
def check_once() -> dict:
    """One look at every running job. Returns what it did, for records and tests."""
    did = {"mailed": [], "picked_up": [], "ended": []}
    for job in store.query("SELECT * FROM query_jobs WHERE status = 'running' ORDER BY started_at"):
        try:
            store.execute("UPDATE query_jobs SET last_checked_at = now() WHERE job_id = %s", (job["job_id"],))
            if _mail_if_long(job):
                did["mailed"].append(job["job_id"])
            outcome = _pick_up_if_left_behind(job)
            if outcome:
                did[outcome].append(job["job_id"])
        except Exception:
            log.exception("the Query Monitor could not check %s", job["job_id"])
    return did


def _mail_if_long(job: dict) -> bool:
    mail_after = limits.get(job["agent"], job["source"] or "*", "long_query_mail_s")
    running_s = (dt.datetime.now(dt.timezone.utc) - job["started_at"]).total_seconds()
    if job["mailed_at"] or running_s < mail_after:
        return False
    to = access.responsible_person(job["agent"])
    if not to:
        return False
    # Claim the mail first, so two workers never send it twice: one mail per query.
    claimed = store.one("UPDATE query_jobs SET mailed_at = now(), mailed_to = %s "
                        "WHERE job_id = %s AND mailed_at IS NULL RETURNING job_id", (to, job["job_id"]))
    if not claimed:
        return False
    job_id = job["job_id"]
    minutes = int(running_s // 60)
    text = (
        f"A query from {access.display_name(job['agent'])} has been running for {minutes} minutes"
        f" ({running_s / 3600:.1f} hours).\n\n"
        f"Job number: {job_id}\n"
        f"Source: {job['source']}\n"
        f"Why it is running: {job.get('why') or 'not given'}\n"
        f"The query (text values hidden):\n{job.get('query') or 'still being written'}\n\n"
        "Nothing is needed from you: no reply means it carries on.\n"
        f"It is stopped after {limits.get(job['agent'], job['source'] or '*', 'time_limit_s') / 3600:g} hours, "
        "unless someone presses Continue.\n\n"
        f"Continue: {mail.dashboard_url(f'/jobs/{job_id}?action=continue')}\n"
        f"Stop:     {mail.dashboard_url(f'/jobs/{job_id}?action=stop')}\n"
        "Both ask you to sign in first.\n")
    try:
        mail.send(to, f"Safe Query: a long query is running ({job_id})", text)
    except mail.MailUnavailable:
        store.execute("UPDATE query_jobs SET mailed_at = NULL, mailed_to = NULL WHERE job_id = %s", (job_id,))
        return False
    audit.record(job_id, "long query mail", agent=job["agent"], responsible=to, source=job["source"],
                 status="running")
    return True


def _pick_up_if_left_behind(job: dict) -> str | None:
    seen = job["heartbeat_at"] or job["started_at"]
    if (dt.datetime.now(dt.timezone.utc) - seen).total_seconds() < LEFT_BEHIND_AFTER_S:
        return None
    if job["picked_up"] >= MAX_PICK_UPS:
        from . import service

        service.end_left_behind(job)
        return "ended"
    claimed = store.one(
        "UPDATE query_jobs SET worker = %s, heartbeat_at = now(), picked_up = picked_up + 1 "
        "WHERE job_id = %s AND status = 'running' AND heartbeat_at IS NOT DISTINCT FROM %s RETURNING job_id",
        (WORKER, job["job_id"], job["heartbeat_at"]))
    if not claimed:
        return None  # another worker took it
    from . import service

    audit.record(job["job_id"], "picked up", agent=job["agent"], source=job["source"], status="running")
    start_job(job["job_id"], lambda: service.continue_left_behind(job))
    return "picked_up"


def loop(stop_event: threading.Event) -> None:
    """Runs inside Safe Query: one look every monitor_every_s."""
    while not stop_event.is_set():
        try:
            check_once()
        except Exception:
            log.exception("the Query Monitor's look failed")
        stop_event.wait(limits.get("*", "*", "monitor_every_s"))


def start_loop() -> threading.Event:
    stop_event = threading.Event()
    threading.Thread(target=loop, args=(stop_event,), daemon=True, name="sq-query-monitor").start()
    return stop_event

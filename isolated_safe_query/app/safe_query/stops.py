"""The stop check (architecture sections 12 and 22).

Before every step, Safe Query checks whether this request, or everything, has been
stopped. If so, it goes no further. The dashboard only adds a stop record; this
fixed rule is what makes the stop real.
"""
from __future__ import annotations

from . import store


class Stopped(Exception):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


def everything_stopped() -> dict | None:
    row = store.one("SELECT action, who, why FROM stop_events WHERE scope = 'everything' "
                    "ORDER BY event_id DESC LIMIT 1")
    return row if row and row["action"] == "stop" else None


def request_stopped(job_id: str) -> dict | None:
    row = store.one("SELECT action, who, why FROM stop_events WHERE scope = 'request' AND job_id = %s "
                    "AND action = 'stop' ORDER BY event_id DESC LIMIT 1", (job_id,))
    return row


def check(job_id: str) -> None:
    everything = everything_stopped()
    if everything:
        raise Stopped(f"Everything was stopped by {everything['who']}: {everything['why']}")
    mine = request_stopped(job_id)
    if mine:
        raise Stopped(f"Stopped by {mine['who']}: {mine['why']}")


def stop(scope: str, who: str, why: str, job_id: str | None = None, action: str = "stop") -> None:
    if not why or not why.strip():
        raise ValueError("a short reason is needed")
    store.execute("INSERT INTO stop_events (scope, job_id, action, who, why) VALUES (%s, %s, %s, %s, %s)",
                  (scope, job_id, action, who, why))

"""What signed-in people may press (architecture sections 20 and 22).

Used by the control dashboard and the links in the long-query mail. Every press needs a
short reason and is saved with who, when and why. The stop itself is real: the Query
Monitor sees the stop record within a second and stops the query in the database.

Who may press what (my call; listed as "to decide while building" in section 34):
- Stop this request and Continue: anyone on the team, so everyone signed in except viewers.
- Stop everything and Resume: managers and tech leads.
"""
from __future__ import annotations

from . import audit, monitor, stops, store
from .reasons import Refused
from .signin import Identity

TEAM = ("managers", "tech-leads", "approvers", "developers", "data-owners")
STOP_EVERYTHING = ("managers", "tech-leads")


def _person(who: Identity, groups: tuple[str, ...]) -> str:
    if who.kind != "person":
        raise Refused("NOT_ALLOWED", "Only signed-in people can press this.")
    if not who.in_group(*groups):
        raise Refused("NOT_ALLOWED")
    return who.email or who.name


def _why(why: str | None) -> str:
    if not why or len(why.strip()) < 3:
        raise Refused("REASON_NEEDED")
    return why.strip()


def _running_job(job_id: str) -> dict:
    job = store.one("SELECT * FROM query_jobs WHERE job_id = %s", (job_id,))
    if not job:
        raise Refused("UNKNOWN_JOB")
    if job["status"] not in ("running", "waiting_for_approval"):
        raise Refused("NOT_RUNNING")
    return job


def stop_request(who: Identity, job_id: str, why: str) -> None:
    person, why = _person(who, TEAM), _why(why)
    job = _running_job(job_id)
    stops.stop("request", person, why, job_id=job_id)
    monitor.stop_running(job_id)  # at once, when the query runs in this worker; else within a second
    store.execute("UPDATE query_jobs SET stopped_by = %s, stop_reason = %s WHERE job_id = %s AND stopped_by IS NULL",
                  (person, audit.hide(why), job_id))
    audit.record(job_id, "stop", agent=job["agent"], responsible=person, status="stopped", why=audit.hide(why))
    if job["status"] == "waiting_for_approval":
        from . import changes

        changes.tick_soon()  # a waiting change ends at once, with nothing changed


def continue_request(who: Identity, job_id: str, why: str) -> int:
    """One more time period for a long query. Returns how many times Continue was pressed."""
    person, why = _person(who, TEAM), _why(why)
    job = _running_job(job_id)
    if monitor.continues(job_id) >= monitor.MAX_CONTINUES:
        raise Refused("CONTINUE_LIMIT")
    stops.stop("request", person, why, job_id=job_id, action="continue")
    store.execute("UPDATE query_jobs SET continued_by = %s WHERE job_id = %s", (person, job_id))
    audit.record(job_id, "continue", agent=job["agent"], responsible=person, status="running", why=audit.hide(why))
    return monitor.continues(job_id)


def stop_everything(who: Identity, why: str) -> None:
    person, why = _person(who, STOP_EVERYTHING), _why(why)
    stops.stop("everything", person, why)
    audit.record("everything", "stop everything", responsible=person, status="stopped", why=audit.hide(why))


def resume(who: Identity, why: str) -> None:
    person, why = _person(who, STOP_EVERYTHING), _why(why)
    if not stops.everything_stopped():
        raise Refused("NOT_RUNNING", "Nothing is stopped.")
    stops.stop("everything", person, why, action="resume")
    audit.record("everything", "resume", responsible=person, status="resumed", why=audit.hide(why))

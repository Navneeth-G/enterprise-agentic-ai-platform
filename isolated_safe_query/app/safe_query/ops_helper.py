"""The Ops helper (architecture section 11, agent 7).

Explains to tech leads, in plain words, why a request failed, was stopped or was slow.
It gets the request's records with private values hidden, never data, and has no tools.
Its explanation is shown on the dashboard and kept as a record.
"""
from __future__ import annotations

import logging
import threading

from . import agents, audit, pii, store

log = logging.getLogger(__name__)
HELPER = "Ops helper"


def records_of(job_id: str) -> dict:
    """What the Ops helper may see: the steps and the outcome, private values hidden."""
    steps = [
        {"step": s["step"], "name": s["step_name"], "by": s["actor"], "try": s["try_number"],
         "decision": s["decision"], "reason": audit.hide(s["reason"]),
         "seconds": round((s["ended_at"] - s["started_at"]).total_seconds(), 1) if s["ended_at"] else None}
        for s in store.query("SELECT * FROM step_events WHERE job_id = %s ORDER BY event_id", (job_id,))]
    events = [
        {"event": e["event"], "status": e["status"], "reason_code": e["reason_code"],
         "source": e["source"], "template": e["template"], "seconds": (e["duration_ms"] or 0) / 1000}
        for e in store.query("SELECT * FROM audit_log WHERE job_id = %s ORDER BY audit_id", (job_id,))]
    job = store.one("SELECT status, started_at, updated_at, stopped_by, stop_reason, mailed_at FROM query_jobs "
                    "WHERE job_id = %s", (job_id,))
    outcome = None
    if job:
        outcome = {"status": job["status"], "stopped_by": job["stopped_by"], "stop_reason": audit.hide(job["stop_reason"]),
                   "long_query_mail_sent": job["mailed_at"] is not None,
                   "minutes": round((job["updated_at"] - job["started_at"]).total_seconds() / 60, 1)}
    return {"steps": steps, "events": events, "outcome": outcome}


def explain(job_id: str) -> str | None:
    records = records_of(job_id)
    try:
        out, version = agents.ask("ops_helper", agents.OpsExplanation, job_id, records=records)
        text, _ = pii.mask_text(out.explanation.strip()[:2000])
    except (agents.ModelUnavailable, agents.AgentAnswerUnusable, pii.PiiCheckFailed) as exc:
        log.warning("the Ops helper could not explain %s: %s", job_id, type(exc).__name__)
        return None
    finally:
        agents.flush()
    store.execute("INSERT INTO ops_explanations (job_id, explanation, instructions) VALUES (%s, %s, %s)",
                  (job_id, text, f"ops_helper v{version}"))
    return text


def explain_soon(job_id: str) -> None:
    """In the background, so the asker never waits for it."""
    threading.Thread(target=explain, args=(job_id,), daemon=True, name=f"sq-ops-{job_id}").start()


def latest(job_id: str) -> str | None:
    row = store.one("SELECT explanation FROM ops_explanations WHERE job_id = %s ORDER BY explanation_id DESC LIMIT 1",
                    (job_id,))
    return row["explanation"] if row else None

"""One request as a line in time: every step, the agent calls inside it, and what they cost."""
from __future__ import annotations

import datetime as dt
import json

from .. import limits, records, store
from . import data, words


def _pretty(value) -> str:
    return "" if value is None else json.dumps(value, indent=1, ensure_ascii=False, default=str)


def _call(c: dict) -> dict:
    name = words.AGENT_JOBS.get(c["agent"], (c["agent"], ""))[0]
    return {"call_id": c["call_id"], "agent": c["agent"], "agent_name": name,
            "version": c["instructions_version"], "model": c["model"], "seconds": c["duration_ms"] / 1000,
            "input_tokens": c["input_tokens"], "output_tokens": c["output_tokens"],
            "tokens": (c["input_tokens"] or 0) + (c["output_tokens"] or 0), "outcome": c["outcome"],
            "given": _pretty(c["given"]), "answered": _pretty(c["answered"]),
            "lookups": [_pretty(one) for one in c["lookups"] or []]}


def build(job_id: str) -> dict | None:
    job = data.job(job_id)
    if not job:
        return None
    row = store.one("SELECT started_at, updated_at FROM query_jobs WHERE job_id = %s", (job_id,))
    events = store.query("SELECT event_id, started_at, ended_at FROM step_events WHERE job_id = %s", (job_id,))
    times = {e["event_id"]: (e["started_at"], e["ended_at"] or e["started_at"]) for e in events}
    start = min([row["started_at"], *(t[0] for t in times.values())])
    last = dt.datetime.now(dt.timezone.utc) if job["status"] == "running" else row["updated_at"]
    end = max([last, *(t[1] for t in times.values())])
    total = max((end - start).total_seconds(), 0.001)

    waiting = records.calls_for(job_id)
    recorded = bool(waiting)
    bars = []
    for e in job["events"]:
        began, ended = times[e["event_id"]]
        mine = [c for c in waiting
                if words.AGENT_JOBS.get(c["agent"], (c["agent"], ""))[0] in e["actor"] and began <= c["started_at"] <= ended]
        waiting = [c for c in waiting if c not in mine]
        calls = [_call(c) for c in mine]
        start_pct = min(100.0, max(0.0, (began - start).total_seconds() / total * 100))
        width_pct = min(100.0 - start_pct, max(0.0, (ended - began).total_seconds() / total * 100))
        bars.append({"event_id": e["event_id"], "step": e["step"], "name": e["name"], "actor": e["actor"],
                     "try": e["try"], "start_pct": round(start_pct, 3), "width_pct": int(width_pct * 1000) / 1000,
                     "seconds": (ended - began).total_seconds(), "decision": e["decision"], "reason": e["reason"],
                     "checks": e["checks"], "checks_passed": sum(1 for c in e["checks"] if c["passed"]),
                     "checks_total": len(e["checks"]), "calls": calls,
                     "tokens": sum(c["tokens"] for c in calls),
                     "lookups": sum(len(c["lookups"]) for c in calls)})
    other = [_call(c) for c in waiting]
    tokens = sum(b["tokens"] for b in bars) + sum(c["tokens"] for c in other) if recorded else None
    ready_made = bool(job["template"]) and not recorded  # a ready-made query is run by fixed rules alone
    price = limits.defaults().get("price_per_1k_tokens", 0)
    return {"job": job, "status": job["status"], "total_s": total, "tokens": tokens,
            "money": tokens / 1000 * price if price and tokens is not None else None,
            "tries": job["steps"]["tries"], "max_tries": job["steps"]["max_tries"], "bars": bars,
            "other_calls": other, "recorded": recorded, "ready_made": ready_made}

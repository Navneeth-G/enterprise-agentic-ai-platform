"""Plain words for the dashboard: times, lengths of time, statuses and what an agent may do."""
from __future__ import annotations

import datetime as dt

STATUS_WORDS = {
    "received": "Received", "answered": "Answered", "running": "Working",
    "waiting_for_approval": "Waiting for approval", "need_more_info": "Asked a question back", "refused": "Refused",
    "failed": "Could not answer", "stopped": "Stopped", "expired": "Timed out",
}
_CHANGES = {"can_add_rows": "add rows", "can_change_rows": "change rows", "can_delete_rows": "delete rows",
            "can_change_tables": "change tables"}


# each agent: its name, as the steps give it, and its one job
AGENT_JOBS = {
    "context_finder": ("Context finder", "Picks the tables a request is about."),
    "query_writer": ("Query writer", "Writes the query that answers the request."),
    "query_checker": ("Query checker", "Judges whether the query answers what was asked."),
    "result_checker": ("Result checker", "Judges whether the result makes sense."),
    "explainer": ("Explainer", "Puts answers, steps, changes and stories in plain words."),
    "label_helper": ("Label helper", "Suggests whether a column holds private data."),
    "ops_helper": ("Ops helper", "Explains to tech leads why a request failed or was slow."),
}


def when(value) -> str:
    """'21 Dec 2026, 15:43 UTC' from a time or its ISO text."""
    if not value:
        return ""
    if isinstance(value, str):
        try:
            value = dt.datetime.fromisoformat(value)
        except ValueError:
            return value
    if not isinstance(value, dt.datetime):
        return f"{value.day} {value:%b %Y}"
    if value.tzinfo:
        value = value.astimezone(dt.timezone.utc)
    return f"{value.day} {value:%b %Y, %H:%M} UTC"


def duration(seconds: float) -> str:
    for size, unit in ((3600, "hour"), (60, "minute")):
        if seconds >= size and seconds % size == 0:
            number = int(seconds // size)
            return f"{number} {unit}{'' if number == 1 else 's'}"
    return f"{seconds:g} second{'' if seconds == 1 else 's'}"


def status_words(status: str) -> str:
    return STATUS_WORDS.get(status, (status or "").replace("_", " ").capitalize())


def _joined(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def settings_sentence(card: dict) -> str:
    """What this agent may do, in two or three sentences, from its switches."""
    on = {s["name"]: s["on"] for s in card.get("switches") or []}
    if not on:
        return ""
    reads = [w for n, w in (("can_read_data", "data"), ("can_read_definitions", "definitions")) if on.get(n)]
    changes = [w for n, w in _CHANGES.items() if on.get(n)]
    out = [f"May read {_joined(reads)}." if reads else "May not read anything."]
    if not changes:
        out.append("May not change anything.")
    else:
        out.append(f"May {_joined(changes)}.")
        out.append("Every change needs approval." if on.get("ask_approval") else "Changes run without approval.")
        out.append("A backup is taken first." if on.get("take_backup") else "No backup is taken.")
    return " ".join(out)

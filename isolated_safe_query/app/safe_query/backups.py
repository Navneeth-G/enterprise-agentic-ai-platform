"""Safe Query's own backup space (architecture section 21, milestone 14).

A backup holds real data, including private values. So it lives in its own blob
container, separate from the business databases and from the audit copy, and only
these fixed rules read or write it: no agent, no request and not the dashboard.
The dashboard sees only which backups exist, never what is inside.

- A backup is taken inside the change itself, just before it runs (connectors/base.py).
- It expires after keep_backups_days (30, my call). A week before, one mail lists the
  backups about to expire; anyone allowed can press Keep longer. No reply means it is deleted.
- Deleting an expired backup is housekeeping by fixed rules, not a request.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os

from . import access, audit, mail, store
from .reasons import Refused
from .signin import Identity

log = logging.getLogger(__name__)
CONTAINER = "sq-backups"
REMIND_DAYS = 7
CAN_KEEP_OR_UNDO = ("managers", "tech-leads", "approvers")


class BackupFailed(Exception):
    pass


def _container():
    from azure.storage.blob import BlobServiceClient

    conn = os.environ.get("BACKUP_BLOB_CONNECTION")
    if not conn:
        raise BackupFailed("there is no backup space")
    container = BlobServiceClient.from_connection_string(conn).get_container_client(CONTAINER)
    try:
        container.create_container()
    except Exception:
        pass
    return container


def save(job_id: str, source: str, table: str, kind: str, columns: list[str], rows: list[tuple],
         key_columns: list[str], keep_days: float) -> str:
    """Writes the copy, then its record. Any failure raises, and then the change doesn't run."""
    number = store.one("SELECT nextval('backup_numbers') AS n")["n"]
    backup_id = f"b-{number:04d}"
    blob = f"{backup_id}.json"
    body = json.dumps({"backup_id": backup_id, "job_id": job_id, "source": source, "table": table, "kind": kind,
                       "columns": columns, "key_columns": key_columns, "rows": [list(r) for r in rows]},
                      default=str)
    try:
        _container().upload_blob(blob, body, overwrite=False)
    except BackupFailed:
        raise
    except Exception as exc:
        raise BackupFailed(type(exc).__name__) from None
    expires = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=keep_days)
    store.execute("INSERT INTO backups (backup_id, job_id, source, table_name, kind, key_columns, columns, row_count, "
                  "blob_name, expires_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                  (backup_id, job_id, source, table, kind, key_columns, columns, len(rows), blob, expires))
    return backup_id


def load(backup_id: str) -> dict:
    """For fixed rules only (Undo)."""
    row = info(backup_id)
    if row["deleted"]:
        raise Refused("BACKUP_GONE")
    return json.loads(_container().download_blob(row["blob_name"]).readall())


def info(backup_id: str) -> dict:
    row = store.one("SELECT * FROM backups WHERE backup_id = %s", (backup_id,))
    if not row:
        raise Refused("UNKNOWN_BACKUP")
    events = store.query("SELECT event, by_whom, why, new_expires_at, created_at FROM backup_events WHERE backup_id = %s "
                         "ORDER BY event_id", (backup_id,))
    expires = row["expires_at"]
    for e in events:
        if e["event"] == "kept longer" and e["new_expires_at"]:
            expires = max(expires, e["new_expires_at"])
    return {**row, "expires": expires, "deleted": any(e["event"] == "deleted" for e in events),
            "reminded": any(e["event"] == "reminded" for e in events),
            "used_for_undo": any(e["event"] == "used for undo" for e in events), "events": events}


def listing() -> list[dict]:
    """What the dashboard may show: which backups exist, never what is inside."""
    out = []
    for r in store.query("SELECT backup_id FROM backups ORDER BY created_at DESC LIMIT 200"):
        b = info(r["backup_id"])
        out.append({k: b[k] for k in ("backup_id", "job_id", "source", "table_name", "kind", "row_count",
                                      "created_at", "expires", "deleted", "used_for_undo")})
    return out


def keep_longer(who: Identity, backup_id: str, why: str, days: float = 30) -> dt.datetime:
    if who.kind != "person" or not who.in_group(*CAN_KEEP_OR_UNDO):
        raise Refused("NOT_ALLOWED")
    if not why or len(why.strip()) < 3:
        raise Refused("REASON_NEEDED")
    b = info(backup_id)
    if b["deleted"]:
        raise Refused("BACKUP_GONE")
    new = max(b["expires"], dt.datetime.now(dt.timezone.utc)) + dt.timedelta(days=days)
    store.execute("INSERT INTO backup_events (backup_id, event, by_whom, why, new_expires_at) "
                  "VALUES (%s, 'kept longer', %s, %s, %s)", (backup_id, who.email or who.name, why.strip(), new))
    audit.record(b["job_id"], "backup kept longer", responsible=who.email or who.name, status=backup_id,
                 why=audit.hide(why))
    return new


def housekeeping(now: dt.datetime | None = None) -> dict:
    """Once a day: one reminder mail a week before; expired backups are deleted."""
    now = now or dt.datetime.now(dt.timezone.utc)
    did = {"reminded": [], "deleted": []}
    soon_by_person: dict[str, list[dict]] = {}
    for r in store.query("SELECT backup_id FROM backups"):
        b = info(r["backup_id"])
        if b["deleted"]:
            continue
        if b["expires"] <= now:
            try:
                _container().delete_blob(b["blob_name"])
            except Exception as exc:
                if "BlobNotFound" not in type(exc).__name__ + str(exc):
                    log.warning("backup %s could not be deleted yet: %s", b["backup_id"], type(exc).__name__)
                    continue
            store.execute("INSERT INTO backup_events (backup_id, event, by_whom, why) VALUES (%s, 'deleted', "
                          "'fixed rule', 'expired')", (b["backup_id"],))
            audit.record(b["job_id"], "backup deleted", status=b["backup_id"], why="expired")
            did["deleted"].append(b["backup_id"])
        elif b["expires"] - now <= dt.timedelta(days=REMIND_DAYS) and not b["reminded"]:
            agent = (store.one("SELECT agent FROM change_requests WHERE job_id = %s LIMIT 1", (b["job_id"],))
                     or {}).get("agent")
            to = access.responsible_person(agent) if agent else None
            for person in filter(None, {to, *_approvers_of(b["job_id"])}):
                soon_by_person.setdefault(person, []).append(b)
            store.execute("INSERT INTO backup_events (backup_id, event, by_whom) VALUES (%s, 'reminded', 'fixed rule')",
                          (b["backup_id"],))
            did["reminded"].append(b["backup_id"])
    for person, items in soon_by_person.items():  # one mail per person, listing them all
        lines = "\n".join(f"- {b['backup_id']}: {b['row_count']} rows of {b['table_name']} ({b['source']}), "
                          f"deleted on {b['expires']:%Y-%m-%d}. Keep longer: "
                          f"{mail.dashboard_url('/backups/' + b['backup_id'])}" for b in items)
        try:
            mail.send(person, "Safe Query: backups about to expire",
                      f"These backups will be deleted in a week or less:\n\n{lines}\n\n"
                      "No reply means they are deleted. Anyone allowed can press Keep longer.\n")
        except mail.MailUnavailable:
            pass
    return did


def _approvers_of(job_id: str) -> list[str]:
    from . import switches

    row = store.one("SELECT approvers_list FROM change_requests WHERE job_id = %s ORDER BY created_at DESC LIMIT 1",
                    (job_id,))
    return switches.approver_lists().get(row["approvers_list"], []) if row else []

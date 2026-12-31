"""The audit log and step records (architecture section 24).

Safe Query can only add to these records. A copy of every audit record goes to
blob storage that can't be changed once written (Azurite on the PC, Azure Blob
Storage with a write-once policy at work). Nothing runs without a record: if the
audit log can't be written, the request doesn't run (section 28).

Private values are hidden in every record, and no record holds real result rows.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import threading

from psycopg.types.json import Jsonb

from . import pii, store

log = logging.getLogger(__name__)
COPY_CONTAINER = "audit-copy"


class AuditUnavailable(Exception):
    pass


def hide(text: str | None) -> str | None:
    """Text as it may be recorded: private values found in it are hidden."""
    if not text:
        return text
    try:
        return pii.mask_text(text)[0]
    except pii.PiiCheckFailed:
        return "<hidden: the private value check could not run>"


def record(job_id: str, event: str, **fields) -> int:
    allowed = ("agent", "responsible", "request", "why", "source", "template", "query", "tables_used", "status",
               "reason_code", "checks", "result_summary", "rows_returned", "masked_columns", "duration_ms")
    data = {k: v for k, v in fields.items() if k in allowed}
    if "checks" in data and data["checks"] is not None:
        data["checks"] = Jsonb(data["checks"])
    cols = ["job_id", "event", *data]
    try:
        row = store.one(
            f"INSERT INTO audit_log ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) RETURNING audit_id",
            (job_id, event, *data.values()))
    except Exception as exc:
        raise AuditUnavailable(type(exc).__name__) from None
    copy_soon()
    return row["audit_id"]


def step(job_id: str, step_no: int, step_name: str, actor: str, started_at: dt.datetime, decision: str,
         reason: str | None = None, try_number: int = 1, detail: dict | None = None) -> None:
    store.execute(
        "INSERT INTO step_events (job_id, step, step_name, actor, try_number, started_at, ended_at, decision, reason, "
        "detail) VALUES (%s,%s,%s,%s,%s,%s,now(),%s,%s,%s)",
        (job_id, step_no, step_name, actor, try_number, started_at, decision, reason,
         Jsonb(detail) if detail is not None else None))


def summary_of(rows: int, columns: list[str], masked: list[str]) -> str:
    text = f"{rows} rows, {len(columns)} columns"
    if masked:
        text += ", " + ", ".join(masked) + " masked"
    return text


# --- the copy that can't be changed -------------------------------------------------
_copy_lock = threading.Lock()


def _container():
    from azure.storage.blob import BlobServiceClient

    conn = os.environ.get("AUDIT_BLOB_CONNECTION")
    if not conn:
        return None
    service = BlobServiceClient.from_connection_string(conn)
    container = service.get_container_client(COPY_CONTAINER)
    try:
        container.create_container()
    except Exception:
        pass
    return container


def copy_pending(limit: int = 500) -> int:
    """Copy audit records that are not yet in blob storage. Each blob is written once."""
    from azure.core.exceptions import ResourceExistsError

    with _copy_lock:
        container = _container()
        if container is None:
            return 0
        rows = store.query(
            "SELECT a.* FROM audit_log a LEFT JOIN audit_copies c ON c.audit_id = a.audit_id "
            "WHERE c.audit_id IS NULL ORDER BY a.audit_id LIMIT %s", (limit,))
        copied = 0
        for row in rows:
            name = f"{row['created_at']:%Y/%m/%d}/{row['audit_id']:012d}-{row['job_id']}-{row['event']}.json"
            body = json.dumps(row, default=str, sort_keys=True)
            try:
                container.upload_blob(name, body, overwrite=False)  # write once
            except ResourceExistsError:
                pass
            store.execute("INSERT INTO audit_copies (audit_id, blob_name) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                          (row["audit_id"], name))
            copied += 1
        return copied


def copy_soon() -> None:
    def run():
        try:
            copy_pending()
        except Exception as exc:  # the copier tries again later; the database record is already safe
            log.warning("audit copy will be retried: %s", type(exc).__name__)

    threading.Thread(target=run, daemon=True).start()

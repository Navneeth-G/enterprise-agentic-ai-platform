"""Column labels: private, safe or not sure (architecture section 18).

"Not sure" is treated as private: agents see real values only from columns marked
safe. A column with no label yet is checked by name first: a name that looks
private is labelled private from the start; anything else is "not sure".
If either Safe Query's labels or the catalog say a column is private, it is private.
"""
from __future__ import annotations

import re
import time

from . import store

PRIVATE_NAME = re.compile(
    r"(^|_)(name|first_?name|last_?name|full_?name|surname|email|e_?mail|mail|phone|mobile|tel|fax|address|"
    r"street|city|zip|postcode|postal|ssn|bsn|nin|tax_?id|passport|birth|dob|iban|account|card|salary|"
    r"password|pwd|secret|token|api_?key|ip_?address|contact)(_|$)",
    re.IGNORECASE,
)

_cache: dict[str, tuple[float, dict]] = {}
CACHE_SECONDS = 5


def name_looks_private(column: str) -> bool:
    return bool(PRIVATE_NAME.search(column))


def labels_for(source: str) -> dict[tuple[str, str, str], str]:
    hit = _cache.get(source)
    if hit and time.time() - hit[0] < CACHE_SECONDS:
        return hit[1]
    rows = store.query("SELECT schema_name, table_name, column_name, label FROM column_labels WHERE source = %s",
                       (source,))
    labels = {(r["schema_name"].upper(), r["table_name"].upper(), r["column_name"].upper()): r["label"] for r in rows}
    _cache[source] = (time.time(), labels)
    return labels


def forget_cache() -> None:
    _cache.clear()


def label_function(source: str, catalog_labels: dict | None = None):
    """(schema, table, column) -> 'private' | 'safe' | 'not_sure', the strictest of every opinion."""
    labels = labels_for(source)
    catalog_labels = catalog_labels or {}

    def label_of(schema: str, table: str, column: str) -> str:
        key = (schema.upper(), table.upper(), column.upper())
        ours, catalogs = labels.get(key), catalog_labels.get(key)
        if "private" in (ours, catalogs):
            return "private"
        if ours is None:
            # Names first. The catalog alone can't make a column safe: a person confirms that.
            return "private" if name_looks_private(column) else "not_sure"
        return ours

    return label_of


def set_label(source: str, table: str, column: str, label: str, how_known: str,
              suggested_by: str | None = None, confirmed_by: str | None = None) -> None:
    if label not in ("private", "safe", "not_sure"):
        raise ValueError(label)
    sch, _, tab = table.upper().partition(".")
    row = (source, sch, tab, column.upper(), label, how_known, suggested_by, confirmed_by)
    store.execute(
        "INSERT INTO column_labels (source, schema_name, table_name, column_name, label, how_known, suggested_by, "
        "confirmed_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (source, schema_name, table_name, column_name) "
        "DO UPDATE SET label = EXCLUDED.label, how_known = EXCLUDED.how_known, suggested_by = EXCLUDED.suggested_by, "
        "confirmed_by = EXCLUDED.confirmed_by, updated_at = now()", row)
    store.execute(
        "INSERT INTO column_label_history (source, schema_name, table_name, column_name, label, how_known, "
        "suggested_by, confirmed_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", row)
    forget_cache()

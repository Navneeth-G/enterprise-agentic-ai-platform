"""The data catalog (architecture section 9, input 2), and the small context package
each agent gets (section 13).

The catalog is plugged in: for now a small file per source (config/catalog/), later the
knowledge base. With no catalog, Safe Query works from names only and says it is less sure.
Text in the catalog is information, never an instruction.
"""
from __future__ import annotations

import json
import os
import time
import urllib.request
from pathlib import Path
from typing import Callable

import yaml

from .guardrails.sql_guard import table_allowed

CATALOG_DIR = Path(os.environ.get("CATALOG_DIR", Path(__file__).resolve().parent.parent / "config" / "catalog"))
_override: dict[str, dict] = {}  # tests plug in a different catalog here
_remote_kb_cache: dict[str, tuple[float, dict]] = {}
_remote_kb_fetcher: Callable[[str, str], dict | None] | None = None
REMOTE_KB_TTL_SECONDS = float(os.environ.get("KNOWLEDGE_BASE_CACHE_TTL_S", "10"))


# What the Context finder reads at most: about half of the small model's 8,192-token window.
CONTEXT_BUDGET = 16000


def _fetch_from_knowledge_base(source: str) -> dict | None:
    """Pull verified catalog over standard HTTP REST from the isolated Agentic Knowledge Base service.

    Zero code coupling: uses only a standard GET `{KNOWLEDGE_BASE_URL}/api/v1/catalog/export/{source}`.
    Falls back cleanly to local YAML if `KNOWLEDGE_BASE_URL` is unset or unreachable.
    """
    kb_url = os.environ.get("KNOWLEDGE_BASE_URL", "").strip().rstrip("/")
    if not kb_url and _remote_kb_fetcher is None:
        return None

    cached = _remote_kb_cache.get(source)
    if cached and (time.time() - cached[0]) < REMOTE_KB_TTL_SECONDS:
        return json.loads(json.dumps(cached[1]))

    try:
        if _remote_kb_fetcher is not None:
            data = _remote_kb_fetcher(kb_url, source)
        else:
            req = urllib.request.Request(
                f"{kb_url}/api/v1/catalog/export/{source}",
                headers={"Accept": "application/json", "X-Actor-Id": "safe-query-service", "X-Actor-Role": "DOWNSTREAM_AGENT"},
            )
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        if isinstance(data, dict) and data.get("tables"):
            _remote_kb_cache[source] = (time.time(), data)
            return json.loads(json.dumps(data))
    except Exception:
        return None
    return None


def clear_remote_kb_cache() -> None:
    _remote_kb_cache.clear()


def load(source: str) -> dict | None:
    if source in _override:
        return _override[source]
    remote_cat = _fetch_from_knowledge_base(source)
    if remote_cat is not None:
        return _with_fixes(source, remote_cat)
    path = CATALOG_DIR / f"{source}.yaml"
    if not path.exists():
        return None
    return _with_fixes(source, yaml.safe_load(path.read_text(encoding="utf-8")))


def _with_fixes(source: str, cat: dict) -> dict:
    """Meanings fixed by people after a reported mistake win over the file (section 19)."""
    try:
        from . import store

        fixes = store.query("SELECT table_name, column_name, meaning FROM catalog_fixes WHERE source = %s "
                            "ORDER BY fix_id", (source,))
    except Exception:
        return cat
    tables = {k.upper(): k for k in (cat.get("tables") or {})}
    for f in fixes:
        key = tables.get(f["table_name"])
        if not key:
            continue
        cols = cat["tables"][key].setdefault("columns", {})
        col = next((c for c in cols if c.upper() == f["column_name"]), f["column_name"].lower())
        entry = dict(cols.get(col) or {})
        entry.update(meaning=f["meaning"], sureness="final")
        cols[col] = entry
    return cat


def plug_in(source: str, catalog: dict | None) -> None:
    """Tests use this to try another catalog (for example one with hidden orders in it)."""
    if catalog is None:
        _override.pop(source, None)
    else:
        _override[source] = catalog


def _tables(cat: dict | None) -> dict[str, dict]:
    return {name.upper(): {**(info or {}), "name": name} for name, info in ((cat or {}).get("tables") or {}).items()}


def catalog_labels(source: str) -> dict:
    """The catalog's labels, for the strictest-label rule: (SCHEMA, TABLE, COLUMN) -> label."""
    out = {}
    for full, info in _tables(load(source)).items():
        sch, _, tab = full.partition(".")
        for column, col in (info.get("columns") or {}).items():
            if isinstance(col, dict) and col.get("label"):
                out[(sch, tab, column.upper())] = str(col["label"]).lower()
    return out


def role_tables(schema: dict, allowed: set[str]) -> list[str]:
    """Every real table and view this role may see, as SCHEMA.TABLE."""
    out = []
    for sch, tables in schema.items():
        for tab in tables:
            name = f"{sch}.{tab}".upper()
            if table_allowed(name, allowed):
                out.append(name)
    return sorted(out)


def entries_for_role(source: str, schema: dict, allowed: set[str]) -> list[dict]:
    """What the Context finder reads: the catalog entries this role may see, short. Never data."""
    cat = _tables(load(source))
    out = []
    for name in role_tables(schema, allowed):
        info = cat.get(name, {})
        sch, _, tab = name.partition(".")
        real = _real_columns(schema, sch, tab)
        out.append({"table": f"{sch.lower()}.{tab}" if not info else info["name"],
                    "purpose": info.get("purpose", "(no catalog entry: known from its name only)"),
                    "one_row_is": info.get("one_row_is"),
                    "columns": list(real)})
    joins = [j for j in ((load(source) or {}).get("joins") or [])
             if all(table_allowed(".".join(p.strip().split(".")[:2]).upper(), allowed) for p in j.split("="))]
    if joins:
        out.append({"joins": joins})
    return out


def fit_to_budget(request: str, entries: list[dict], budget_chars: int = CONTEXT_BUDGET) -> list[dict]:
    """A short list is read whole. A long one keeps the tables closest in meaning to the request, each with
    the tables it joins to, so it fits the small model's window. The closest table is always kept."""
    if len(json.dumps(entries)) <= budget_chars:
        return entries
    from . import search

    tables = [e for e in entries if "table" in e]
    joins = [j for e in entries if "joins" in e for j in e["joins"]]
    ends = [{".".join(p.strip().split(".")[:2]).upper() for p in j.split("=")} for j in joins]
    position = {e["table"].upper(): i for i, e in enumerate(tables)}

    def listed(kept: list[int]) -> list[dict]:
        names = {tables[i]["table"].upper() for i in kept}
        useful = [j for j, both in zip(joins, ends) if both <= names]
        return [tables[i] for i in sorted(kept)] + ([{"joins": useful}] if useful else [])

    texts = [f"{e['table']}: {e.get('purpose') or ''} Columns: {', '.join(e['columns'])}" for e in tables]
    kept: list[int] = []
    for i in search.closest(request, texts, len(texts)):
        name = tables[i]["table"].upper()
        neighbours = [position[other] for both in ends if name in both for other in sorted(both - {name})
                      if other in position]
        for j in [i, *neighbours]:
            if j not in kept and (not kept or len(json.dumps(listed(kept + [j]))) <= budget_chars):
                kept.append(j)
    return listed(kept)


def _real_columns(schema: dict, sch: str, tab: str) -> dict[str, str]:
    for s, tables in schema.items():
        if s.upper() != sch:
            continue
        for t, cols in tables.items():
            if t.upper() == tab:
                return cols
    return {}


def usable(schema: dict, allowed: set[str], names: list[str]) -> list[str]:
    """The names (SCHEMA.TABLE) that are real tables inside the role, without repeats."""
    picked = [n.upper() for n in names if table_allowed(n.upper(), allowed)]
    return [n for n in dict.fromkeys(picked) if _real_columns(schema, *n.partition(".")[::2])]


def package(source: str, schema: dict, allowed: set[str], chosen: list[str], label_of,
            dialect: str, functions: list[str], joins: list[str] | None = None,
            notes: list[str] | None = None) -> dict:
    """The small context package for the Query writer and the checkers: only the chosen tables,
    only inside the role, with each column's type, meaning, how sure it is, and its label."""
    cat = load(source)
    cat_tables = _tables(cat)
    names = usable(schema, allowed, chosen)
    tables = []
    less_sure = []
    for name in names:
        sch, _, tab = name.partition(".")
        info = cat_tables.get(name, {})
        cols = []
        for column, dtype in _real_columns(schema, sch, tab).items():
            col = (info.get("columns") or {}).get(column) or {}
            meaning = col.get("meaning") if isinstance(col, dict) else None
            sureness = col.get("sureness") if isinstance(col, dict) else None
            if meaning and sureness == "AI guess":
                less_sure.append(f"{tab}.{column} means: {meaning} (AI guess, not approved)")
            cols.append({"column": column, "type": dtype, "label": label_of(sch, tab, column),
                         "meaning": meaning or "(not in the catalog)", "sureness": sureness or "unknown"})
        if not info:
            less_sure.append(f"{tab} has no catalog entry; its meaning is guessed from names")
        tables.append({"table": info.get("name") or f"{sch.lower()}.{tab}", "purpose": info.get("purpose"),
                       "one_row_is": info.get("one_row_is"), "rows": info.get("rows"), "columns": cols})
    all_joins = (cat or {}).get("joins") or []
    picked = {n for n in names}
    useful = [j for j in all_joins
              if all(".".join(p.strip().split(".")[:2]).upper() in picked for p in j.split("="))]
    from . import config

    cat_label = (
        f"agentic_knowledge_base ({cat.get('snapshot_version', 'live')})"
        if (cat and cat.get("provider") == "agentic_knowledge_base")
        else ("small catalog file" if cat else "none: working from names only, less sure")
    )
    return {"source": source, "dialect": dialect, "source_facts": config.source(source).get("writer_hints", []),
            "tables": tables,
            "joins": list(dict.fromkeys(useful + [j for j in (joins or []) if j in all_joins])),
            "notes": (notes or [])[:5], "allowed_extra_functions": sorted(functions),
            "catalog": cat_label,
            "less_sure": less_sure}

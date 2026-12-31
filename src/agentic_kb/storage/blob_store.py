"""Immutable Versioned Knowledge Base Snapshot Store (Local Disk -> Azure Blob Storage).

Each compiled version (v001, v002, v003...) is an immutable, self-contained bundle containing:
1. manifest.json          — Provenance, approval status (PRODUCTION_GOOD vs EXPERIMENTAL_PENDING), token stats
2. cards/                 — Human-readable Atomic Knowledge Cards (Markdown + YAML frontmatter + [[wiki_links]])
3. graph_snapshot.json    — Full cross-DB property graph (SQL Server, Oracle, Snowflake, Scripts, Concepts)
4. index.sqlite           — Self-contained portable SQLite FTS5 + Vector/TF-IDF + Recursive CTE Graph Engine

Downstream MCP & API queries read EXCLUSIVELY from the version pointed to by `registry.json -> production_version`,
guaranteeing zero production pollution while candidate versions await SME/Manager review and 1-second rollback.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml


def _slugify(text: str) -> str:
    return re.sub(r"[^a-zA-Z0-9._-]+", "_", text).strip("_")


SEARCH_STOPWORDS = {
    "what", "where", "which", "who", "when", "why", "how", "is", "are", "was", "were",
    "do", "does", "did", "can", "could", "should", "would", "will", "my", "me", "you",
    "your", "i", "we", "our", "the", "a", "an", "of", "in", "on", "to", "for", "with",
    "from", "and", "or", "tell", "show", "give", "please", "name", "type", "desc",
}


def _tokenize(text: str) -> list[str]:
    return [
        t
        for t in re.findall(r"[a-zA-Z0-9_]{2,}", (text or "").lower())
        if t not in SEARCH_STOPWORDS
    ]


class BlobSnapshotStore:
    """Manages immutable KB version snapshots and atomic production pointer swaps."""

    def __init__(self, blob_root_dir: Path, backend: str = "local"):
        self.blob_root_dir = Path(blob_root_dir)
        self.backend = backend
        self.blob_root_dir.mkdir(parents=True, exist_ok=True)
        self.registry_path = self.blob_root_dir / "registry.json"
        self._ensure_registry()

    def _ensure_registry(self) -> None:
        if not self.registry_path.exists():
            initial = {
                "production_version": None,
                "latest_experimental_version": None,
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "updated_by": "system",
                "versions": {},
            }
            self.registry_path.write_text(json.dumps(initial, indent=2), encoding="utf-8")

    def get_registry(self) -> dict[str, Any]:
        self._ensure_registry()
        return json.loads(self.registry_path.read_text(encoding="utf-8"))

    def _save_registry(self, reg: dict[str, Any]) -> None:
        reg["updated_at"] = datetime.now(timezone.utc).isoformat()
        tmp_path = self.registry_path.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(reg, indent=2), encoding="utf-8")
        tmp_path.replace(self.registry_path)

    def next_version_id(self) -> str:
        reg = self.get_registry()
        existing_nums = [
            int(v[1:])
            for v in reg.get("versions", {}).keys()
            if v.startswith("v") and v[1:].isdigit()
        ]
        nxt = (max(existing_nums) + 1) if existing_nums else 1
        return f"v{nxt:03d}"

    def compile_and_write_snapshot(
        self,
        entities: list[dict[str, Any]],
        claims_by_entity: dict[str, list[dict[str, Any]]],
        edges: list[dict[str, Any]],
        raw_corpus_tokens: int,
        author: str = "compiler_dag",
        promote_to_production: bool = False,
        notes: str = "",
    ) -> dict[str, Any]:
        """Compile Atomic Knowledge Cards + Portable Hybrid SQLite/Graph Snapshot into a new immutable version."""
        reg = self.get_registry()
        version_id = self.next_version_id()
        parent_version = reg.get("production_version")
        v_dir = self.blob_root_dir / version_id
        cards_dir = v_dir / "cards"
        (cards_dir / "terms").mkdir(parents=True, exist_ok=True)
        (cards_dir / "objects").mkdir(parents=True, exist_ok=True)
        (cards_dir / "flows").mkdir(parents=True, exist_ok=True)

        # Build adjacency maps for [[wiki_links]] inside Atomic Knowledge Cards
        outgoing_map: dict[str, list[dict[str, Any]]] = {}
        incoming_map: dict[str, list[dict[str, Any]]] = {}
        for e in edges:
            outgoing_map.setdefault(e["source_entity_id"], []).append(e)
            incoming_map.setdefault(e["target_entity_id"], []).append(e)

        compiled_cards_tokens = 0
        card_records: list[dict[str, Any]] = []

        for ent in entities:
            eid = ent["entity_id"]
            claims = claims_by_entity.get(eid, [])
            out_edges = outgoing_map.get(eid, [])
            in_edges = incoming_map.get(eid, [])

            frontmatter = {
                "entity_id": eid,
                "canonical_name": ent["canonical_name"],
                "entity_type": ent["entity_type"],
                "database_platform": ent["database_platform"],
                "status": ent["status"],
                "confidence": round(float(ent["confidence"]), 2),
                "locked_by_manager": bool(ent.get("locked_by_manager", False)),
                "version": version_id,
            }
            lines = [
                "---",
                yaml.safe_dump(frontmatter, sort_keys=False).strip(),
                "---",
                f"# {ent['canonical_name']} (`{eid}`)",
                "",
                "## Verified Summary",
                ent["active_summary"] or "_UNKNOWN: Pending developer clarification._",
                "",
            ]
            meta = ent.get("metadata", {})
            if meta:
                lines.append("## Technical Metadata")
                for k, v in meta.items():
                    lines.append(f"- **{k}**: `{json.dumps(v) if isinstance(v, (dict, list)) else v}`")
                lines.append("")

            if out_edges or in_edges:
                lines.append("## Cross-Database Lineage & Links")
                for oe in out_edges:
                    lines.append(
                        f"- **Outgoing (`{oe['relation_type']}`)**: `[[{oe['target_entity_id']}]]` _(provenance: {oe['provenance']})_"
                    )
                for ie in in_edges:
                    lines.append(
                        f"- **Incoming (`{ie['relation_type']}`)**: from `[[{ie['source_entity_id']}]]` _(provenance: {ie['provenance']})_"
                    )
                lines.append("")

            if claims:
                lines.append("## Claims & Governance Audit History")
                for c in claims[:6]:
                    lines.append(
                        f"- `[{c['status']} | {int(float(c['confidence']) * 100)}%]` **{c['attribute_name']}**: "
                        f"{c['claim_value']} _(by {c['author_id']} [{c['author_role']}], ref: {c['source_citation']})_"
                    )
                lines.append("")

            card_md = "\n".join(lines)
            compiled_cards_tokens += max(1, len(card_md) // 4)

            subfolder = (
                "terms"
                if ent["entity_type"] == "business_term"
                else ("flows" if ent["entity_type"] == "workflow" else "objects")
            )
            rel_card_path = f"cards/{subfolder}/{_slugify(eid)}.md"
            (v_dir / rel_card_path).write_text(card_md, encoding="utf-8")

            searchable_blob = " ".join(
                [
                    ent["canonical_name"],
                    eid,
                    ent["database_platform"],
                    ent["entity_type"],
                    ent["active_summary"],
                    json.dumps(meta),
                    " ".join(c["claim_value"] for c in claims if c["status"] != "SUPERSEDED"),
                ]
            )
            tf_vec = dict(Counter(_tokenize(searchable_blob)))
            card_records.append(
                {
                    "entity": ent,
                    "claims": claims,
                    "card_path": rel_card_path,
                    "card_markdown": card_md,
                    "searchable_blob": searchable_blob,
                    "tf_vector": tf_vec,
                }
            )

        # Write portable graph_snapshot.json
        graph_payload = {"version": version_id, "nodes": entities, "edges": edges}
        (v_dir / "graph_snapshot.json").write_text(json.dumps(graph_payload, indent=2), encoding="utf-8")

        # Build self-contained portable index.sqlite (FTS5 + TF-IDF cosine vector + Recursive Graph CTE)
        self._build_portable_sqlite_index(v_dir / "index.sqlite", card_records, edges)

        # Automatically promote v001 if no production version exists yet, or if requested
        make_prod = promote_to_production or (reg.get("production_version") is None)
        status_label = "PRODUCTION_GOOD" if make_prod else "EXPERIMENTAL_PENDING_REVIEW"

        manifest = {
            "version": version_id,
            "parent_version": parent_version,
            "status": status_label,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "created_by": author,
            "notes": notes,
            "stats": {
                "total_entities": len(entities),
                "total_lineage_edges": len(edges),
                "manager_locked_count": sum(1 for e in entities if e.get("locked_by_manager")),
                "dev_verified_count": sum(
                    1 for e in entities if e["status"] in {"DEV_VERIFIED", "CORROBORATED"}
                ),
                "disputed_count": sum(1 for e in entities if e["status"] == "DISPUTED"),
                "unknown_gaps_count": sum(1 for e in entities if e["status"] == "UNKNOWN"),
                "raw_corpus_tokens": raw_corpus_tokens,
                "compiled_cards_tokens": compiled_cards_tokens,
            },
        }
        (v_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

        # Update master registry atomically
        if make_prod and reg.get("production_version"):
            old_prod = reg["production_version"]
            if old_prod in reg["versions"]:
                reg["versions"][old_prod]["status"] = "ARCHIVED_PREVIOUS_PROD"
        reg["versions"][version_id] = manifest
        if make_prod:
            reg["production_version"] = version_id
        else:
            reg["latest_experimental_version"] = version_id
        reg["updated_by"] = author
        self._save_registry(reg)
        return manifest

    def _build_portable_sqlite_index(
        self, sqlite_path: Path, card_records: list[dict[str, Any]], edges: list[dict[str, Any]]
    ) -> None:
        conn = sqlite3.connect(str(sqlite_path))
        try:
            conn.executescript(
                """
                CREATE TABLE kb_nodes (
                    entity_id TEXT PRIMARY KEY,
                    canonical_name TEXT NOT NULL,
                    entity_type TEXT NOT NULL,
                    database_platform TEXT NOT NULL,
                    status TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    locked_by_manager INTEGER NOT NULL,
                    active_summary TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    claims_json TEXT NOT NULL,
                    card_path TEXT NOT NULL,
                    card_markdown TEXT NOT NULL,
                    tf_vector_json TEXT NOT NULL
                );

                CREATE VIRTUAL TABLE kb_fts USING fts5(
                    entity_id UNINDEXED,
                    canonical_name,
                    database_platform,
                    searchable_blob
                );

                CREATE TABLE kb_edges (
                    source_entity_id TEXT NOT NULL,
                    target_entity_id TEXT NOT NULL,
                    relation_type TEXT NOT NULL,
                    provenance TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    metadata_json TEXT NOT NULL
                );
                CREATE INDEX idx_kb_edges_src ON kb_edges(source_entity_id);
                CREATE INDEX idx_kb_edges_tgt ON kb_edges(target_entity_id);
                """
            )
            for rec in card_records:
                ent = rec["entity"]
                conn.execute(
                    "INSERT INTO kb_nodes VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        ent["entity_id"],
                        ent["canonical_name"],
                        ent["entity_type"],
                        ent["database_platform"],
                        ent["status"],
                        float(ent["confidence"]),
                        1 if ent.get("locked_by_manager") else 0,
                        ent["active_summary"],
                        json.dumps(ent.get("metadata", {})),
                        json.dumps(rec["claims"]),
                        rec["card_path"],
                        rec["card_markdown"],
                        json.dumps(rec["tf_vector"]),
                    ),
                )
                conn.execute(
                    "INSERT INTO kb_fts (entity_id, canonical_name, database_platform, searchable_blob) "
                    "VALUES (?, ?, ?, ?)",
                    (
                        ent["entity_id"],
                        ent["canonical_name"],
                        ent["database_platform"],
                        rec["searchable_blob"],
                    ),
                )
            for e in edges:
                conn.execute(
                    "INSERT INTO kb_edges VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        e["source_entity_id"],
                        e["target_entity_id"],
                        e["relation_type"],
                        e["provenance"],
                        float(e.get("confidence", 0.9)),
                        json.dumps(e.get("metadata", {})),
                    ),
                )
            conn.commit()
        finally:
            conn.close()

    def promote_or_rollback_version(self, target_version: str, actor_id: str) -> dict[str, Any]:
        """1-second atomic pointer swap in registry.json (used for SME promotion OR emergency rollback)."""
        reg = self.get_registry()
        if target_version not in reg.get("versions", {}):
            raise KeyError(f"Snapshot version '{target_version}' does not exist in Blob Storage.")
        prev_prod = reg.get("production_version")
        if prev_prod and prev_prod in reg["versions"] and prev_prod != target_version:
            reg["versions"][prev_prod]["status"] = "ARCHIVED_PREVIOUS_PROD"
        reg["versions"][target_version]["status"] = "PRODUCTION_GOOD"
        reg["production_version"] = target_version
        if reg.get("latest_experimental_version") == target_version:
            reg["latest_experimental_version"] = None
        reg["updated_by"] = actor_id
        self._save_registry(reg)
        return reg

    # ------------------------------------------------------------------
    # Fast Read-Only Querying Against Active Production Snapshot
    # ------------------------------------------------------------------
    def _get_version_db_path(self, version_id: str | None = None) -> tuple[str | None, Path | None]:
        reg = self.get_registry()
        vid = version_id or reg.get("production_version")
        if not vid:
            return None, None
        db_file = self.blob_root_dir / vid / "index.sqlite"
        if not db_file.exists():
            return None, None
        return vid, db_file

    def search_snapshot(
        self,
        query: str,
        top_k: int = 5,
        db_filter: str | None = None,
        entity_type: str | None = None,
        version_id: str | None = None,
    ) -> dict[str, Any]:
        """Hybrid BM25/Keyword + Cosine TF-Vector + Trust-Weighted Retrieval against immutable snapshot."""
        vid, db_file = self._get_version_db_path(version_id)
        if not vid or not db_file:
            return {"version": None, "results": []}

        q_tokens = Counter(_tokenize(query))
        if not q_tokens:
            return {"version": vid, "results": []}
        q_norm = math.sqrt(sum(v * v for v in q_tokens.values())) or 1.0
        q_lower = query.strip().lower()

        conn = sqlite3.connect(str(db_file))
        conn.row_factory = sqlite3.Row
        try:
            sql = "SELECT * FROM kb_nodes WHERE 1=1"
            params: list[Any] = []
            if db_filter:
                sql += " AND LOWER(database_platform) = LOWER(?)"
                params.append(db_filter)
            if entity_type:
                sql += " AND LOWER(entity_type) = LOWER(?)"
                params.append(entity_type)
            rows = conn.execute(sql, params).fetchall()

            scored: list[tuple[float, dict[str, Any]]] = []
            for r in rows:
                tf_vec: dict[str, int] = json.loads(r["tf_vector_json"])
                dot = sum(q_tokens[t] * tf_vec.get(t, 0) for t in q_tokens)
                d_norm = math.sqrt(sum(v * v for v in tf_vec.values())) or 1.0
                cosine = dot / (q_norm * d_norm)

                # Exact / substring name boost (only for non-trivial queries >= 3 chars)
                cname_lower = r["canonical_name"].lower()
                eid_lower = r["entity_id"].lower()
                exact_boost = 0.0
                if q_lower == cname_lower or q_lower == eid_lower:
                    exact_boost = 0.65
                elif len(q_lower) >= 3 and (cname_lower in q_lower or q_lower in cname_lower):
                    exact_boost = 0.35
                elif any(len(tok) >= 3 and tok in cname_lower for tok in q_tokens):
                    exact_boost = 0.20

                # Trust & authority boost (prefer Manager-Locked & Dev-Verified over Unknown shells)
                trust_boost = float(r["confidence"]) * 0.12 if (cosine >= 0.08 or exact_boost > 0) else 0.0
                score = cosine + exact_boost + trust_boost
                if score < 0.12:
                    continue

                item = {
                    "entity_id": r["entity_id"],
                    "canonical_name": r["canonical_name"],
                    "entity_type": r["entity_type"],
                    "database_platform": r["database_platform"],
                    "status": r["status"],
                    "confidence": float(r["confidence"]),
                    "locked_by_manager": bool(r["locked_by_manager"]),
                    "active_summary": r["active_summary"],
                    "metadata": json.loads(r["metadata_json"]),
                    "claims": json.loads(r["claims_json"]),
                    "card_path": r["card_path"],
                    "relevance_score": round(score, 4),
                }
                scored.append((score, item))

            scored.sort(key=lambda pair: pair[0], reverse=True)
            return {"version": vid, "results": [item for _, item in scored[:top_k]]}
        finally:
            conn.close()

    def traverse_lineage_subgraph(
        self, asset_query: str, max_hops: int = 2, version_id: str | None = None
    ) -> dict[str, Any]:
        """Multi-hop upstream & downstream graph traversal using Recursive SQLite CTEs."""
        vid, db_file = self._get_version_db_path(version_id)
        if not vid or not db_file:
            return {"version": None, "anchor": None, "nodes": [], "edges": []}

        hits = self.search_snapshot(asset_query, top_k=1, version_id=vid)["results"]
        if not hits:
            return {"version": vid, "anchor": None, "nodes": [], "edges": []}

        anchor = hits[0]
        anchor_id = anchor["entity_id"]
        hops = max(1, min(4, max_hops))

        conn = sqlite3.connect(str(db_file))
        conn.row_factory = sqlite3.Row
        try:
            edge_rows = conn.execute(
                """
                WITH RECURSIVE walk(node_id, depth, visited) AS (
                    SELECT ?, 0, ?
                    UNION ALL
                    SELECT
                        CASE WHEN e.source_entity_id = w.node_id THEN e.target_entity_id ELSE e.source_entity_id END,
                        w.depth + 1,
                        w.visited || '|' || CASE WHEN e.source_entity_id = w.node_id THEN e.target_entity_id ELSE e.source_entity_id END
                    FROM walk w
                    JOIN kb_edges e ON (e.source_entity_id = w.node_id OR e.target_entity_id = w.node_id)
                    WHERE w.depth < ?
                      AND instr(w.visited, CASE WHEN e.source_entity_id = w.node_id THEN e.target_entity_id ELSE e.source_entity_id END) = 0
                )
                SELECT DISTINCT e.*
                FROM kb_edges e
                WHERE e.source_entity_id IN (SELECT node_id FROM walk)
                  AND e.target_entity_id IN (SELECT node_id FROM walk)
                """,
                (anchor_id, anchor_id, hops),
            ).fetchall()

            node_ids = {anchor_id}
            edges_out = []
            for er in edge_rows:
                node_ids.add(er["source_entity_id"])
                node_ids.add(er["target_entity_id"])
                edges_out.append(
                    {
                        "source_entity_id": er["source_entity_id"],
                        "target_entity_id": er["target_entity_id"],
                        "relation_type": er["relation_type"],
                        "provenance": er["provenance"],
                        "confidence": float(er["confidence"]),
                        "metadata": json.loads(er["metadata_json"]),
                    }
                )

            placeholders = ",".join("?" for _ in node_ids)
            node_rows = conn.execute(
                f"SELECT entity_id, canonical_name, entity_type, database_platform, status, "
                f"confidence, locked_by_manager, active_summary, metadata_json FROM kb_nodes "
                f"WHERE entity_id IN ({placeholders})",
                tuple(node_ids),
            ).fetchall()
            nodes_out = [
                {
                    "entity_id": nr["entity_id"],
                    "canonical_name": nr["canonical_name"],
                    "entity_type": nr["entity_type"],
                    "database_platform": nr["database_platform"],
                    "status": nr["status"],
                    "confidence": float(nr["confidence"]),
                    "locked_by_manager": bool(nr["locked_by_manager"]),
                    "active_summary": nr["active_summary"],
                    "metadata": json.loads(nr["metadata_json"]),
                }
                for nr in node_rows
            ]

            return {
                "version": vid,
                "anchor": anchor,
                "hops": hops,
                "nodes": nodes_out,
                "edges": edges_out,
            }
        finally:
            conn.close()

    def get_snapshot_manifest(self, version_id: str | None = None) -> dict[str, Any] | None:
        reg = self.get_registry()
        vid = version_id or reg.get("production_version")
        if not vid:
            return None
        m_path = self.blob_root_dir / vid / "manifest.json"
        if not m_path.exists():
            return None
        return json.loads(m_path.read_text(encoding="utf-8"))

    def read_card_markdown(self, entity_id: str, version_id: str | None = None) -> str | None:
        vid, db_file = self._get_version_db_path(version_id)
        if not vid or not db_file:
            return None
        conn = sqlite3.connect(str(db_file))
        try:
            row = conn.execute(
                "SELECT card_markdown FROM kb_nodes WHERE entity_id = ?", (entity_id,)
            ).fetchone()
            return row[0] if row else None
        finally:
            conn.close()

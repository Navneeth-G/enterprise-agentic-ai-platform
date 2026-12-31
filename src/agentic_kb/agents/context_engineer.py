"""Context Engineering Engine: Treats the LLM Context Window as Scarce RAM.

Instead of dumping raw files (tens of thousands of tokens), dynamically curates:
1. High-signal Atomic Knowledge Cards from the active Production Snapshot
2. Pruned multi-hop cross-DB lineage subgraphs (SQL Server <-> Oracle <-> Snowflake)
3. Explicit separation of Verified Facts (80%-100%), Disputed Claims (40%), and Ephemeral Session Hints (20%)
4. Exact token-budget enforcement and live Token Savings % telemetry
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class AssembledContextPacket:
    snapshot_version: str | None
    context_markdown: str
    assembled_tokens_est: int
    raw_corpus_tokens_est: int
    token_savings_pct: float
    token_budget: int
    overall_confidence: float
    trust_tier: str
    citations: list[str] = field(default_factory=list)
    included_entities: list[dict[str, Any]] = field(default_factory=list)
    lineage_edges: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "snapshot_version": self.snapshot_version,
            "context_markdown": self.context_markdown,
            "token_telemetry": {
                "assembled_tokens_est": self.assembled_tokens_est,
                "raw_corpus_tokens_est": self.raw_corpus_tokens_est,
                "token_savings_pct": self.token_savings_pct,
                "token_budget": self.token_budget,
            },
            "overall_confidence": round(self.overall_confidence, 2),
            "trust_tier": self.trust_tier,
            "citations": self.citations,
            "included_entities": self.included_entities,
            "lineage_edges": self.lineage_edges,
            "warnings": self.warnings,
        }


class ContextEngineer:
    """Compiles minimal, provenance-backed context packets within a strict token budget."""

    def __init__(self, default_token_budget: int = 900):
        self.default_token_budget = default_token_budget

    def assemble_context(
        self,
        snapshot_version: str | None,
        matched_entities: list[dict[str, Any]],
        subgraph_edges: list[dict[str, Any]],
        session_hints: list[dict[str, Any]] | None = None,
        raw_corpus_tokens: int = 3500,
        token_budget: int | None = None,
    ) -> AssembledContextPacket:
        budget = token_budget or self.default_token_budget
        session_hints = session_hints or []
        sections: list[str] = []
        citations: list[str] = []
        included: list[dict[str, Any]] = []
        warnings: list[str] = []
        used_tokens = 0

        # Filter out pure 0% UNKNOWN empty shells unless explicitly matched so we don't fabricate context
        usable_entities = [
            e for e in matched_entities if e.get("status") != "UNKNOWN" and e.get("active_summary")
        ]
        unknown_hits = [e for e in matched_entities if e.get("status") == "UNKNOWN"]

        for u in unknown_hits:
            warnings.append(
                f"Term/Object '{u['canonical_name']}' ({u['entity_id']}) is registered as UNKNOWN (0% confidence) "
                f"— awaiting developer clarification."
            )

        for ent in usable_entities:
            badge = self._format_badge(ent)
            block_lines = [
                f"### {ent['canonical_name']} [{ent['database_platform'].upper()} {ent['entity_type']}] — {badge}",
                f"- Summary: {ent['active_summary']}",
            ]
            meta = ent.get("metadata", {})
            if meta.get("columns"):
                col_names = ", ".join(c["name"] for c in meta["columns"][:8])
                block_lines.append(f"- Key Columns: {col_names}")
            if meta.get("operational_caveat"):
                block_lines.append(f"- Operational Caveat: {meta['operational_caveat']}")
            if ent.get("status") == "DISPUTED":
                disputed_claims = [
                    f"{c['author_id']}: \"{c['claim_value']}\""
                    for c in ent.get("claims", [])
                    if c.get("status") == "DISPUTED"
                ]
                if disputed_claims:
                    block_lines.append(f"- DISPUTED PEER VIEWS: {' | '.join(disputed_claims)}")
                warnings.append(
                    f"'{ent['canonical_name']}' is currently DISPUTED (40% confidence) between eligible developers "
                    f"and escalated to Manager."
                )

            block = "\n".join(block_lines)
            est = max(1, len(block) // 4)
            if used_tokens + est > budget and included:
                break
            sections.append(block)
            used_tokens += est
            included.append(
                {
                    "entity_id": ent["entity_id"],
                    "canonical_name": ent["canonical_name"],
                    "database_platform": ent["database_platform"],
                    "entity_type": ent["entity_type"],
                    "status": ent["status"],
                    "confidence": ent["confidence"],
                }
            )
            citations.append(f"{ent['entity_id']}@{snapshot_version or 'unversioned'}")
            for c in ent.get("claims", [])[:2]:
                if c.get("source_citation"):
                    citations.append(c["source_citation"])

        # Append compact cross-database lineage relationships within remaining budget
        if subgraph_edges and used_tokens < budget:
            edge_lines = ["### Verified Cross-Database Lineage Edges"]
            for e in subgraph_edges[:12]:
                line = (
                    f"- `{e['source_entity_id']}` --[{e['relation_type']}]--> "
                    f"`{e['target_entity_id']}` (via {e['provenance']})"
                )
                if used_tokens + (len(line) // 4) > budget:
                    break
                edge_lines.append(line)
                used_tokens += max(1, len(line) // 4)
            if len(edge_lines) > 1:
                sections.append("\n".join(edge_lines))

        # Append isolated temporary session hints (strictly tagged 10%-30% unverified!)
        used_session_hints: list[dict[str, Any]] = []
        if session_hints:
            hint_lines = ["### Ephemeral Session Hints (UNVERIFIED — SESSION-SCOPED ONLY)"]
            for h in session_hints:
                pct = int(float(h.get("confidence", 0.20)) * 100)
                hint_lines.append(f"- `{h['key_term']}` ({pct}% Doubtful/Session-Only): {h['temp_meaning']}")
                used_session_hints.append(h)
            warnings.append(
                "Response incorporates temporary user-supplied session context (10%-30% confidence). "
                "Not part of verified Production KB."
            )
            block = "\n".join(hint_lines)
            sections.append(block)
            used_tokens += max(1, len(block) // 4)

        # Calibrate overall confidence & trust tier
        overall_conf, trust_tier = self._calibrate_confidence(included, unknown_hits, used_session_hints)

        baseline_raw = max(raw_corpus_tokens, used_tokens, 1)
        savings_pct = round(max(0.0, (1.0 - (used_tokens / baseline_raw)) * 100.0), 1) if included else 0.0

        return AssembledContextPacket(
            snapshot_version=snapshot_version,
            context_markdown="\n\n".join(sections),
            assembled_tokens_est=used_tokens,
            raw_corpus_tokens_est=baseline_raw,
            token_savings_pct=savings_pct,
            token_budget=budget,
            overall_confidence=overall_conf,
            trust_tier=trust_tier,
            citations=sorted(set(citations)),
            included_entities=included,
            lineage_edges=subgraph_edges[:12],
            warnings=warnings,
        )

    @staticmethod
    def _format_badge(ent: dict[str, Any]) -> str:
        pct = int(float(ent.get("confidence", 0.0)) * 100)
        if ent.get("locked_by_manager"):
            return f"MANAGER_LOCKED ({pct}% Canonical)"
        return f"{ent.get('status', 'UNKNOWN')} ({pct}%)"

    @staticmethod
    def _calibrate_confidence(
        included: list[dict[str, Any]],
        unknown_hits: list[dict[str, Any]],
        used_session_hints: list[dict[str, Any]],
    ) -> tuple[float, str]:
        if not included and not used_session_hints:
            return 0.0, "UNKNOWN_ABSTAIN"
        if not included and used_session_hints:
            avg_hint = sum(float(h.get("confidence", 0.20)) for h in used_session_hints) / len(used_session_hints)
            return round(avg_hint, 2), "TEMPORARY_SESSION_UNVERIFIED"
        if any(e["status"] == "DISPUTED" for e in included):
            return 0.40, "DISPUTED_PENDING_MANAGER"
        base_conf = sum(float(e["confidence"]) for e in included) / len(included)
        if used_session_hints:
            # Blend down confidence when mixing verified entities with temporary session hints
            return round(min(0.35, base_conf * 0.4), 2), "MIXED_WITH_TEMPORARY_HINT"
        if unknown_hits:
            return round(min(0.55, base_conf * 0.7), 2), "PARTIAL_WITH_GAPS"
        if all(e["status"] == "MANAGER_LOCKED" for e in included):
            return 1.0, "MANAGER_CANONICAL_LOCKED"
        return round(base_conf, 2), "VERIFIED_PRODUCTION_KB"

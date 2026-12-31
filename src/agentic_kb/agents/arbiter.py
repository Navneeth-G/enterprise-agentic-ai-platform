"""Hierarchy-of-Trust Multi-Developer Claim & Conflict Arbitrator.

Implements the exact enterprise human-in-the-loop truth protocol:
1. 1st of X Eligible Developers responding immediately unblocks an UNKNOWN entity -> DEV_VERIFIED (80%).
2. 2nd Eligible Developer giving a semantically equivalent answer -> CORROBORATED (90%).
3. Another Eligible Developer disagreeing ("No, that's wrong!") -> Neither silently overwrites the other!
   Both claims remain recorded, status shifts to DISPUTED (40%), and an automatic escalation email/alert
   is dispatched to the Manager with side-by-side competing claims.
4. Manager adjudication applies a 100% Canonical Hard Lock (MANAGER_LOCKED). Once locked by the Manager,
   NO developer and NO automated LLM document run can override or reopen disputes on it.
"""

from __future__ import annotations

import re
from typing import Any

from agentic_kb.plugins.notifications import NotificationDispatcher
from agentic_kb.security.guardrails import SecurityGuardrails
from agentic_kb.security.rbac import ActorContext, PermissionDeniedError, Role
from agentic_kb.storage.state_db import StateDB


def _normalize_tokens(text: str) -> set[str]:
    stopwords = {
        "the", "and", "for", "that", "this", "with", "from", "means", "stands", "table",
        "holds", "stores", "data", "used", "into", "is", "are", "of", "in", "to", "a", "an",
    }
    return {
        tok
        for tok in re.findall(r"[a-zA-Z0-9_]{2,}", (text or "").lower())
        if tok not in stopwords
    }


class ClaimConflictArbiter:
    """Enforces authority weights, peer contradiction detection, and Manager canonical hard-locks."""

    NEGATION_CHALLENGE_RE = re.compile(
        r"\b(wrong|incorrect|not\s+true|not\s+correct|actually\s+means|disagree|false|instead\s+of)\b",
        re.IGNORECASE,
    )

    def __init__(self, state_db: StateDB, notifier: NotificationDispatcher):
        self.state_db = state_db
        self.notifier = notifier

    def submit_developer_claim(
        self,
        actor: ActorContext,
        entity_id: str,
        claim_value: str,
        attribute_name: str = "business_meaning",
        entity_type: str = "business_term",
        canonical_name: str | None = None,
        database_platform: str = "domain",
        source_citation: str = "developer_portal",
    ) -> dict[str, Any]:
        """Process a knowledge contribution from one of the X Eligible Developers."""
        self.state_db.assert_serving_allowed()
        actor.require_minimum_role(Role.ELIGIBLE_DEV, "submit permanent knowledge claim")

        guard = SecurityGuardrails.inspect_and_sandbox(claim_value, source_label=f"claim:{actor.actor_id}")
        if not guard.is_safe:
            raise ValueError(
                f"Claim rejected by Prompt Injection Firewall (threats={guard.threats_detected})."
            )
        clean_claim = guard.sanitized_text.strip()

        existing = self.state_db.get_entity(entity_id)
        if not existing:
            existing = self.state_db.upsert_entity_shell(
                entity_id=entity_id,
                entity_type=entity_type,
                canonical_name=canonical_name or entity_id.split(":", 1)[-1],
                database_platform=database_platform,
                status="UNKNOWN",
                confidence=0.0,
            )

        # HARD SHIELD: Manager-locked truth cannot be overridden or disputed by developers!
        if existing.get("locked_by_manager"):
            self.state_db.record_audit(
                actor.actor_id,
                actor.role.value,
                "BLOCKED_OVERRIDE_ON_MANAGER_LOCK",
                entity_id,
                {"attempted_claim": clean_claim},
            )
            raise PermissionDeniedError(
                f"Entity '{existing['canonical_name']}' is permanently MANAGER_LOCKED (100% Canonical Truth). "
                f"Privileged developer edits cannot override Manager-locked definitions."
            )

        # If Manager uses this endpoint directly, delegate straight to canonical lock
        if actor.role == Role.MANAGER:
            return self.apply_manager_canonical_lock(
                actor=actor,
                entity_id=entity_id,
                canonical_value=clean_claim,
                attribute_name=attribute_name,
                entity_type=entity_type,
                canonical_name=existing["canonical_name"],
                database_platform=existing["database_platform"],
            )

        # Find active peer claims on the same attribute
        active_peer_claims = [
            c
            for c in existing.get("claims", [])
            if c["attribute_name"] == attribute_name
            and c["status"] in {"ACTIVE", "CORROBORATED", "DISPUTED"}
            and int(c["authority_weight"]) >= 2
        ]

        # Case 1: First Eligible Developer answering an UNKNOWN or auto-extracted item -> Fast Unblock!
        if not active_peer_claims:
            self.state_db.supersede_claims(entity_id, attribute_name)
            claim_id = self.state_db.add_claim_row(
                entity_id=entity_id,
                attribute_name=attribute_name,
                claim_value=clean_claim,
                author_id=actor.actor_id,
                author_role=actor.role.value,
                authority_weight=actor.authority_weight,
                status="ACTIVE",
                confidence=0.80,
                source_citation=source_citation,
            )
            self.state_db.update_entity_governance_state(
                entity_id=entity_id,
                status="DEV_VERIFIED",
                confidence=0.80,
                active_summary=clean_claim,
                locked_by_manager=False,
            )
            self.state_db.resolve_tickets_for_entity(entity_id, actor.actor_id, ticket_type="MISSING_DEFINITION")
            self.state_db.record_audit(
                actor.actor_id,
                actor.role.value,
                "DEV_CLAIM_ACCEPTED_FIRST_RESPONDER",
                entity_id,
                {"claim_id": claim_id, "confidence": 0.80},
            )
            return {
                "resolution": "DEV_VERIFIED",
                "confidence": 0.80,
                "claim_id": claim_id,
                "entity": self.state_db.get_entity(entity_id),
                "message": "First eligible developer response accepted (80% confidence). Candidate KB unblocked.",
            }

        # Case 2: Another developer (or updated peer input) already exists — check Agreement vs Conflict!
        is_conflict = self._is_contradictory(clean_claim, [c["claim_value"] for c in active_peer_claims])

        if not is_conflict and existing["status"] != "DISPUTED":
            # Peer corroboration! Raise confidence to 90%
            claim_id = self.state_db.add_claim_row(
                entity_id=entity_id,
                attribute_name=attribute_name,
                claim_value=clean_claim,
                author_id=actor.actor_id,
                author_role=actor.role.value,
                authority_weight=actor.authority_weight,
                status="CORROBORATED",
                confidence=0.90,
                source_citation=source_citation,
            )
            self.state_db.update_entity_governance_state(
                entity_id=entity_id,
                status="CORROBORATED",
                confidence=0.90,
                active_summary=existing["active_summary"] or clean_claim,
                locked_by_manager=False,
            )
            self.state_db.record_audit(
                actor.actor_id,
                actor.role.value,
                "DEV_CLAIM_CORROBORATED",
                entity_id,
                {"claim_id": claim_id, "confidence": 0.90},
            )
            return {
                "resolution": "CORROBORATED",
                "confidence": 0.90,
                "claim_id": claim_id,
                "entity": self.state_db.get_entity(entity_id),
                "message": "Peer developer corroborated existing definition. Confidence upgraded to 90%.",
            }

        # Case 3: Peer Conflict! Neither developer overwrites the other — mark DISPUTED (40%) & escalate to Manager!
        claim_id = self.state_db.add_claim_row(
            entity_id=entity_id,
            attribute_name=attribute_name,
            claim_value=clean_claim,
            author_id=actor.actor_id,
            author_role=actor.role.value,
            authority_weight=actor.authority_weight,
            status="DISPUTED",
            confidence=0.40,
            source_citation=source_citation,
        )
        disputed_rows = self.state_db.mark_claims_disputed(entity_id, attribute_name)
        conflict_summary = " | ".join(
            f"[{r['author_id']}]: {r['claim_value']}" for r in disputed_rows
        )
        self.state_db.update_entity_governance_state(
            entity_id=entity_id,
            status="DISPUTED",
            confidence=0.40,
            active_summary=f"DISPUTED MEANING (Pending Manager Adjudication): {conflict_summary}",
            locked_by_manager=False,
        )
        ticket = self.state_db.create_or_update_ticket(
            entity_id=entity_id,
            term_or_object=existing["canonical_name"],
            question_text=(
                f"Eligible developers disagreed on '{existing['canonical_name']}'. "
                f"Manager must select and lock the single canonical truth."
            ),
            ticket_type="PEER_CONFLICT_ESCALATION",
            assigned_role="MANAGER",
            competing_claims=[
                {
                    "claim_id": r["claim_id"],
                    "author_id": r["author_id"],
                    "author_role": r["author_role"],
                    "claim_value": r["claim_value"],
                }
                for r in disputed_rows
            ],
        )
        self.notifier.notify_manager_conflict(
            entity_id=entity_id,
            term_or_object=existing["canonical_name"],
            competing_claims=ticket["competing_claims"],
            ticket_id=ticket["ticket_id"],
        )
        self.state_db.record_audit(
            actor.actor_id,
            actor.role.value,
            "PEER_CONFLICT_ESCALATED_TO_MANAGER",
            entity_id,
            {"claim_id": claim_id, "ticket_id": ticket["ticket_id"]},
        )
        return {
            "resolution": "DISPUTED_ESCALATED_TO_MANAGER",
            "confidence": 0.40,
            "claim_id": claim_id,
            "ticket": ticket,
            "entity": self.state_db.get_entity(entity_id),
            "message": (
                "Conflicting peer definition detected! Entity marked DISPUTED (40% confidence) "
                "and escalated to Manager for final canonical lock."
            ),
        }

    def apply_manager_canonical_lock(
        self,
        actor: ActorContext,
        entity_id: str,
        canonical_value: str,
        attribute_name: str = "business_meaning",
        entity_type: str = "business_term",
        canonical_name: str | None = None,
        database_platform: str = "domain",
    ) -> dict[str, Any]:
        """Manager's absolute override: locks truth at 100% confidence and supersedes all competing claims."""
        self.state_db.assert_serving_allowed()
        actor.require_minimum_role(Role.MANAGER, "apply canonical Manager truth lock")

        guard = SecurityGuardrails.inspect_and_sandbox(canonical_value, source_label=f"manager:{actor.actor_id}")
        if not guard.is_safe:
            raise ValueError(f"Input blocked by security guardrails: {guard.threats_detected}")
        clean_truth = guard.sanitized_text.strip()

        existing = self.state_db.get_entity(entity_id)
        if not existing:
            existing = self.state_db.upsert_entity_shell(
                entity_id=entity_id,
                entity_type=entity_type,
                canonical_name=canonical_name or entity_id.split(":", 1)[-1],
                database_platform=database_platform,
            )

        self.state_db.supersede_claims(entity_id, attribute_name)
        claim_id = self.state_db.add_claim_row(
            entity_id=entity_id,
            attribute_name=attribute_name,
            claim_value=clean_truth,
            author_id=actor.actor_id,
            author_role=Role.MANAGER.value,
            authority_weight=3,
            status="MANAGER_LOCKED",
            confidence=1.0,
            source_citation=f"manager_canonical_override:{actor.actor_id}",
        )
        self.state_db.update_entity_governance_state(
            entity_id=entity_id,
            status="MANAGER_LOCKED",
            confidence=1.0,
            active_summary=clean_truth,
            locked_by_manager=True,
        )
        self.state_db.resolve_tickets_for_entity(entity_id, actor.actor_id)
        self.state_db.record_audit(
            actor.actor_id,
            actor.role.value,
            "MANAGER_CANONICAL_HARD_LOCK",
            entity_id,
            {"claim_id": claim_id, "canonical_truth": clean_truth},
        )
        return {
            "resolution": "MANAGER_LOCKED",
            "confidence": 1.0,
            "claim_id": claim_id,
            "entity": self.state_db.get_entity(entity_id),
            "message": "Canonical truth permanently locked at 100% confidence by Manager. All conflicts closed.",
        }

    @classmethod
    def _is_contradictory(cls, new_text: str, existing_texts: list[str]) -> bool:
        if cls.NEGATION_CHALLENGE_RE.search(new_text):
            return True
        new_toks = _normalize_tokens(new_text)
        if not new_toks:
            return True
        for old in existing_texts:
            old_toks = _normalize_tokens(old)
            if not old_toks:
                continue
            union = new_toks | old_toks
            jaccard = len(new_toks & old_toks) / len(union)
            # Low semantic token overlap between two assertions about the same term indicates divergence
            if jaccard < 0.35:
                return True
        return False

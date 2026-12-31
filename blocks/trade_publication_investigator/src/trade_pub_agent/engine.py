"""7-Step Trade & Account Publication Investigation Playbook with Grounding Verification."""

from __future__ import annotations

import uuid
from typing import Any

from trade_pub_agent.adapters import HttpKBContextAdapter, InvestigationDataPort
from trade_pub_agent.security import ActorContext, assert_safe_text
from trade_pub_agent.storage import TradePubStateDB


class TradePublicationInvestigator:
    def __init__(self, state_db: TradePubStateDB, data_port: InvestigationDataPort, kb_port: HttpKBContextAdapter) -> None:
        self.state_db = state_db
        self.data_port = data_port
        self.kb_port = kb_port

    def investigate(self, entity_id: str, actor: ActorContext, draft_escalation: bool = True) -> dict[str, Any]:
        self.state_db.assert_active()
        assert_safe_text(entity_id)

        inv_id = f"PUBINV-{uuid.uuid4().hex[:10].upper()}"
        checks: list[dict[str, Any]] = []

        # Step 1: Resolve entity
        case = self.data_port.get_case(entity_id)
        checks.append({"step": 1, "check": "RESOLVE_ENTITY", "status": "PASS" if case else "FAIL", "detail": case["entity_id"] if case else f"Entity '{entity_id}' not found"})
        if not case:
            result = {
                "investigation_id": inv_id,
                "entity_id": entity_id,
                "entity_type": "unknown",
                "root_cause": "cause not determined",
                "summary": f"No records found for '{entity_id}'. Cannot determine publication status without evidence.",
                "confidence": 0.0,
                "owning_team": "Unassigned",
                "checks_run": checks,
                "kb_context": {"kb_online": False},
                "grounding_verified": True,
                "ticket_draft": None,
                "approval_ticket": None,
            }
            return self.state_db.save_investigation(result, checks, actor.actor_id)

        resolved_id = case["entity_id"]
        kb_ctx = self.kb_port.lookup_term("DERIV")

        # Step 2: Check data arrival
        self.state_db.assert_active()
        arr = case["arrival"]
        checks.append({"step": 2, "check": "CHECK_DATA_ARRIVAL", "status": "PASS" if arr["arrived"] else "BLOCKED", "detail": arr})

        # Step 3: Check workflow status
        self.state_db.assert_active()
        wf = case["workflow"]
        wf_status = "PASS" if wf["status"] == "PASSED" else ("UNKNOWN" if wf["status"] == "UNKNOWN" else "BLOCKED")
        checks.append({"step": 3, "check": "CHECK_WORKFLOW_STATUS", "status": wf_status, "detail": wf})

        # Step 4: Check eligibility rules
        elig = case["eligibility"]
        if elig is not None:
            checks.append({"step": 4, "check": "CHECK_ELIGIBILITY_RULES", "status": "PASS" if elig["eligible"] else "BLOCKED", "detail": elig})
        else:
            checks.append({"step": 4, "check": "CHECK_ELIGIBILITY_RULES", "status": "SKIPPED_NO_DATA", "detail": None})

        # Step 5: Check sign-offs
        so = case["sign_offs"]
        if so is not None:
            checks.append({"step": 5, "check": "CHECK_SIGN_OFFS", "status": "PASS" if so["complete"] else "BLOCKED", "detail": so})
        else:
            checks.append({"step": 5, "check": "CHECK_SIGN_OFFS", "status": "SKIPPED_NO_DATA", "detail": None})

        # Step 6: Check reference data (PARTY_REF / INSTR_REF)
        ref = case["reference_data"]
        if ref is not None:
            ok_ref = ref["party_ref_ok"] and ref["instr_ref_ok"]
            checks.append({"step": 6, "check": "CHECK_REFERENCE_DATA", "status": "PASS" if ok_ref else "BLOCKED", "detail": ref})
        else:
            checks.append({"step": 6, "check": "CHECK_REFERENCE_DATA", "status": "SKIPPED_NO_DATA", "detail": None})

        # Step 7: Check publication log
        pub = case["publication_log"]
        checks.append({"step": 7, "check": "CHECK_PUBLICATION_LOG", "status": "PASS" if pub["published"] else "PENDING", "detail": pub})

        # Deterministic Root-Cause Verdict
        if pub["published"] and pub["downstream_ack"]:
            root_cause = "ALREADY_PUBLISHED"
            summary = f"{resolved_id} was published at {pub['last_attempt']} with confirmed downstream acknowledgement."
            confidence = 0.99
            needs_ticket = False
        elif not arr["arrived"]:
            root_cause = "DATA_NOT_ARRIVED"
            summary = f"{resolved_id} has not arrived from {arr['source_table']}. Upstream feed is pending."
            confidence = 0.95
            needs_ticket = True
        elif ref is not None and not (ref["party_ref_ok"] and ref["instr_ref_ok"]):
            root_cause = "MISSING_REFERENCE_DATA"
            summary = f"{resolved_id} is blocked on missing reference data keys: {', '.join(ref['missing_keys'])}."
            confidence = 0.96
            needs_ticket = True
        elif wf["status"] == "FAILED":
            root_cause = "WORKFLOW_VALIDATION_FAILED"
            summary = f"{resolved_id} failed at workflow stage {wf['stage']}: {wf['error']}."
            confidence = 0.95
            needs_ticket = True
        elif elig is not None and not elig["eligible"]:
            root_cause = "INELIGIBLE_BY_RULE"
            summary = f"{resolved_id} is intentionally excluded by rule {elig['rule_checked']}: {elig['reason']}."
            confidence = 0.97
            needs_ticket = False
        elif so is not None and not so["complete"]:
            root_cause = "MISSING_SIGN_OFF"
            summary = f"{resolved_id} arrived and passed workflow, eligibility, and reference checks, but sign-off is pending from {so['pending_from']}."
            confidence = 0.96
            needs_ticket = True
        else:
            root_cause = "cause not determined"
            summary = f"Evidence for {resolved_id} is incomplete or ambiguous; no root cause asserted."
            confidence = 0.0
            needs_ticket = True

        # Grounding verification: summary MUST reference exact resolved_id
        grounding_ok = resolved_id in summary

        ticket_draft = None
        approval = None
        if needs_ticket and draft_escalation:
            ticket_draft = {
                "target_system": "ServiceNow (Draft — NOT sent until human approves)",
                "assignment_group": case["owning_team"],
                "short_description": f"[{resolved_id}] Publication investigation: {root_cause}",
                "description": summary,
                "evidence_steps_completed": len(checks),
            }
            approval = self.state_db.create_approval(
                inv_id=inv_id,
                action_type="CREATE_ESCALATION_TICKET",
                summary=f"[{resolved_id}] Draft escalation to {case['owning_team']} ({root_cause})",
                payload=ticket_draft,
            )

        result = {
            "investigation_id": inv_id,
            "entity_id": resolved_id,
            "entity_type": case["entity_type"],
            "client": case["client"],
            "root_cause": root_cause,
            "summary": summary,
            "confidence": confidence,
            "owning_team": case["owning_team"],
            "checks_run": checks,
            "kb_context": {"kb_online": kb_ctx["kb_online"]},
            "grounding_verified": grounding_ok,
            "ticket_draft": ticket_draft,
            "approval_ticket": approval,
        }
        saved = self.state_db.save_investigation(result, checks, actor.actor_id)
        self.state_db.record_audit(actor.actor_id, actor.role.value, "INVESTIGATE_PUBLICATION", resolved_id, {"inv_id": inv_id, "root_cause": root_cause})
        return saved

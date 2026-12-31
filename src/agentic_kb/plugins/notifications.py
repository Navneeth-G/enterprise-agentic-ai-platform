"""Pluggable Alert & Email Notification Dispatcher (In-App Inbox + Optional Corporate SMTP)."""

from __future__ import annotations

import smtplib
from email.message import EmailMessage

from agentic_kb.config import Settings
from agentic_kb.storage.state_db import StateDB


class NotificationDispatcher:
    """Dispatches Ambiguity Tickets to X Eligible Devs and Conflict Escalations to the Manager."""

    def __init__(self, settings: Settings, state_db: StateDB):
        self.settings = settings
        self.state_db = state_db

    def notify_eligible_developers(
        self, term_or_object: str, question: str, context_snippet: str, ticket_id: str
    ) -> list[str]:
        self.state_db.assert_build_allowed()
        subject = f"[KB Need Help] Missing project context for '{term_or_object}'"
        body = (
            f"Hello Eligible Project Developers,\n\n"
            f"Our Agentic Knowledge Base encountered '{term_or_object}' while compiling raw project files, "
            f"and existing documentation + Collibra metadata do not fully define its business meaning.\n\n"
            f"Question: {question}\n"
            f"Context Snippet: \"{context_snippet[:280]}\"\n"
            f"Ticket ID: {ticket_id}\n\n"
            f"Note: Any 1 response among the {len(self.settings.eligible_developers)} eligible developers is enough "
            f"to unblock candidate KB compilation."
        )
        ids: list[str] = []
        for dev_email in self.settings.eligible_developers:
            nid = self.state_db.add_notification(
                recipient=dev_email,
                subject=subject,
                body=body,
                severity="ACTION_REQUIRED",
                related_ticket_id=ticket_id,
            )
            ids.append(nid)
            self._try_smtp_send(dev_email, subject, body)
        return ids

    def notify_manager_conflict(
        self, entity_id: str, term_or_object: str, competing_claims: list[dict[str, object]], ticket_id: str
    ) -> str:
        subject = f"[KB Conflict Escalation] Peer disagreement on '{term_or_object}' requires Manager Lock"
        claim_lines = "\n".join(
            f"  - {c.get('author_id')} ({c.get('author_role')}): \"{c.get('claim_value')}\""
            for c in competing_claims
        )
        body = (
            f"Attention Project Manager ({self.settings.manager_email}),\n\n"
            f"Eligible developers submitted conflicting definitions for '{term_or_object}' ({entity_id}).\n"
            f"Entity status has been downgraded to DISPUTED (40% confidence) to protect downstream agents.\n\n"
            f"Competing Developer Claims:\n{claim_lines}\n\n"
            f"Ticket ID: {ticket_id}\n"
            f"Action Required: Please adjudicate and apply a 100% Canonical Manager Lock in the Command Center."
        )
        nid = self.state_db.add_notification(
            recipient=self.settings.manager_email,
            subject=subject,
            body=body,
            severity="CRITICAL_CONFLICT",
            related_ticket_id=ticket_id,
        )
        self._try_smtp_send(self.settings.manager_email, subject, body)
        return nid

    def notify_manager_snapshot_ready(self, version_id: str, notes: str) -> str:
        subject = f"[KB Review] Candidate Knowledge Base Snapshot {version_id} ready for review"
        body = (
            f"A new candidate Knowledge Base snapshot ({version_id}) has been compiled in Blob Storage.\n"
            f"Summary: {notes}\n"
            f"Until promoted, all downstream MCP/API agents continue reading the current Production version."
        )
        nid = self.state_db.add_notification(
            recipient=self.settings.manager_email,
            subject=subject,
            body=body,
            severity="REVIEW_REQUEST",
        )
        self._try_smtp_send(self.settings.manager_email, subject, body)
        return nid

    def _try_smtp_send(self, recipient: str, subject: str, body: str) -> None:
        if self.settings.smtp_mode != "smtp" or not self.settings.smtp_host:
            return
        try:
            msg = EmailMessage()
            msg["From"] = "agentic-kb-noreply@example.com"
            msg["To"] = recipient
            msg["Subject"] = subject
            msg.set_content(body)
            with smtplib.SMTP(self.settings.smtp_host, self.settings.smtp_port, timeout=5.0) as smtp:
                smtp.send_message(msg)
        except Exception:
            # Never crash core ingestion pipeline if external SMTP relay is unreachable
            pass

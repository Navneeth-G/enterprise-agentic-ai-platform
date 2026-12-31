"""Mails from Safe Query (architecture section 20).

On the PC every mail goes to the pretend mailbox (Mailpit), never to a real person.
At work only MAIL_HOST changes, to the company's mail service.
"""
from __future__ import annotations

import logging
import os
import smtplib
from email.message import EmailMessage

log = logging.getLogger(__name__)


class MailUnavailable(Exception):
    pass


def dashboard_url(path: str = "") -> str:
    return os.environ.get("DASHBOARD_URL", "http://localhost:8090").rstrip("/") + path


def send(to: str, subject: str, text: str) -> None:
    msg = EmailMessage()
    msg["From"] = os.environ.get("MAIL_FROM", "safe-query@example.com")
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(text)
    try:
        with smtplib.SMTP(os.environ.get("MAIL_HOST", "test-mail"), int(os.environ.get("MAIL_PORT", "1025")),
                          timeout=15) as smtp:
            smtp.send_message(msg)
    except OSError as exc:
        log.warning("mail could not be sent: %s", type(exc).__name__)
        raise MailUnavailable(type(exc).__name__) from None

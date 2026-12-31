"""The definition scan (architecture section 14).

Old stored procedures sometimes contain a password written into the code, or real
client names. Before a definition is returned, this fixed rule hides anything that
looks like a password, a key or a private value, and says what it hid. If the scan
itself fails, no definition is returned (section 28).
"""
from __future__ import annotations

import re

from . import pii

MASK = "***"

# (what it is, pattern, group holding the secret value)
SECRET_PATTERNS = [
    ("password", re.compile(r"(?i)\b(password|passwd|pwd)\b\s*[=:]\s*(['\"]?)([^;'\"\s]+)\2"), 3),
    ("password", re.compile(r"(?i)\bidentified\s+by\s+(['\"]?)([^\s'\";]+)\1"), 2),
    ("key", re.compile(r"(?i)\b\w*(api[_-]?key|secret|token|access[_-]?key|client[_-]?secret)\w*\b[^=\n]{0,40}=\s*N?'([^']+)'"), 2),
    ("key", re.compile(r"(?i)\b(AccountKey|SharedAccessSignature|sig)\s*=\s*([^;'\"\s]+)"), 2),
    ("private key", re.compile(r"(-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----)"), 1),
    ("key", re.compile(r"\b((?=[A-Za-z0-9_\-]*\d)(?=[A-Za-z0-9_\-]*[A-Za-z])[A-Za-z0-9_\-]{32,})\b"), 1),
]
LITERALS_AND_COMMENTS = re.compile(r"'(?:[^']|'')*'|--[^\n]*|/\*[\s\S]*?\*/")
KIND_WORDS = {"PERSON": "person name", "EMAIL_ADDRESS": "email address", "PHONE_NUMBER": "phone number",
              "CREDIT_CARD": "card number", "IBAN_CODE": "bank account", "IP_ADDRESS": "IP address"}


class ScanFailed(Exception):
    pass


def scan(text: str) -> tuple[str, list[str]]:
    """The definition with secrets and private values hidden, and a list of what was hidden."""
    if not text:
        return text, []
    try:
        hidden: list[str] = []
        for kind, pattern, group in SECRET_PATTERNS:
            def repl(m, kind=kind, group=group):
                hidden.append(kind)
                start, end = m.span(group)
                s0 = m.start()
                whole = m.group(0)
                return whole[: start - s0] + MASK + whole[end - s0:]
            text = pattern.sub(repl, text)

        # Names, emails and phones live in text values and comments, not in the code itself.
        def private(m):
            part = m.group(0)
            if part.startswith("'"):  # look inside the quotes: names are found better on their own
                inner, kinds = pii.mask_text(part[1:-1])
                hidden.extend(KIND_WORDS.get(k, k.lower().replace("_", " ")) for k in kinds)
                return "'" + inner + "'"
            masked, kinds = pii.mask_text(part)
            hidden.extend(KIND_WORDS.get(k, k.lower().replace("_", " ")) for k in kinds)
            return masked
        text = LITERALS_AND_COMMENTS.sub(private, text)
        return text, sorted(set(hidden))
    except Exception as exc:
        raise ScanFailed(type(exc).__name__) from None

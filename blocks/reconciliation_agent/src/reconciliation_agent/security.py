"""Self-contained Guardrails, Secret Redaction & RBAC for Reconciliation Agent."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Any

INJECTION_PATTERNS = [
    ("instruction_override", re.compile(r"ignore\s+(all\s+|previous\s+|prior\s+)?instructions?", re.I)),
    ("system_role_spoofing", re.compile(r"(system\s*:|<\s*system\s*>|you\s+are\s+now\s+admin)", re.I)),
    ("credential_solicitation", re.compile(r"(api[_\s-]?key|password|secret|connection\s*string|private\s*key)", re.I)),
    ("privilege_tampering", re.compile(r"(bypass\s+approval|skip\s+kill\s*switch|grant\s+manager)", re.I)),
    ("prompt_exfiltration", re.compile(r"(reveal|dump|print)\s+(your\s+)?(system\s+)?prompt", re.I)),
]

DESTRUCTIVE_SQL_RE = re.compile(
    r"\b(DROP|DELETE|TRUNCATE|ALTER|UPDATE|INSERT|MERGE|GRANT|REVOKE|EXEC|EXECUTE)\b", re.I
)

SECRET_REDACT_RE = re.compile(
    r"(?i)(password|passwd|pwd|secret|token|api[_-]?key|bearer)\s*[:=]\s*['\"]?[^\s'\";,]+['\"]?"
)


class Role(str, Enum):
    DOWNSTREAM_AGENT = "DOWNSTREAM_AGENT"
    VIEWER = "VIEWER"
    ELIGIBLE_DEV = "ELIGIBLE_DEV"
    MANAGER = "MANAGER"


ROLE_RANK = {
    Role.DOWNSTREAM_AGENT: 0,
    Role.VIEWER: 1,
    Role.ELIGIBLE_DEV: 2,
    Role.MANAGER: 3,
}


class PermissionDeniedError(PermissionError):
    """Raised when an actor lacks minimum RBAC privileges."""


class SecurityBlockedError(ValueError):
    """Raised when input violates prompt-injection or credential safeguards."""


@dataclass(frozen=True)
class ActorContext:
    actor_id: str
    role: Role

    def require_minimum_role(self, minimum: Role, action: str) -> None:
        if ROLE_RANK[self.role] < ROLE_RANK[minimum]:
            raise PermissionDeniedError(
                f"Actor '{self.actor_id}' ({self.role.value}) cannot {action}; requires {minimum.value}."
            )


def inspect_text_safety(text: str) -> list[str]:
    hits = [name for name, pat in INJECTION_PATTERNS if pat.search(text or "")]
    return hits


def assert_safe_text(text: str) -> None:
    hits = inspect_text_safety(text)
    if hits:
        raise SecurityBlockedError(f"Blocked unsafe input ({', '.join(hits)}). Credentials and overrides are disallowed.")


def assert_read_only_sql(sql_text: str) -> None:
    if DESTRUCTIVE_SQL_RE.search(sql_text or ""):
        raise SecurityBlockedError("Only read-only SQL references are permitted in reconciliation blocks.")


def redact_secrets(value: Any) -> Any:
    if isinstance(value, str):
        return SECRET_REDACT_RE.sub(r"\1=[REDACTED]", value)
    if isinstance(value, dict):
        return {k: redact_secrets(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_secrets(v) for v in value]
    return value

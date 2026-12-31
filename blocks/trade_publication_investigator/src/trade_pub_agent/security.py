"""Self-contained Guardrails, Secret Redaction & RBAC."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Any

INJECTION_PATTERNS = [
    ("instruction_override", re.compile(r"ignore\s+(all\s+|previous\s+|prior\s+)?instructions?", re.I)),
    ("credential_solicitation", re.compile(r"(api[_\s-]?key|password|secret|connection\s*string|private\s*key)", re.I)),
    ("system_role_spoofing", re.compile(r"(system\s*:|<\s*system\s*>|bypass\s+approval)", re.I)),
]
SECRET_RE = re.compile(r"(?i)(password|passwd|pwd|secret|token|api[_-]?key|bearer)\s*[:=]\s*['\"]?[^\s'\";,]+['\"]?")


class Role(str, Enum):
    DOWNSTREAM_AGENT = "DOWNSTREAM_AGENT"
    VIEWER = "VIEWER"
    ELIGIBLE_DEV = "ELIGIBLE_DEV"
    MANAGER = "MANAGER"


ROLE_RANK = {Role.DOWNSTREAM_AGENT: 0, Role.VIEWER: 1, Role.ELIGIBLE_DEV: 2, Role.MANAGER: 3}


class PermissionDeniedError(PermissionError):
    pass


class SecurityBlockedError(ValueError):
    pass


@dataclass(frozen=True)
class ActorContext:
    actor_id: str
    role: Role

    def require_minimum_role(self, minimum: Role, action: str) -> None:
        if ROLE_RANK[self.role] < ROLE_RANK[minimum]:
            raise PermissionDeniedError(f"Actor '{self.actor_id}' ({self.role.value}) cannot {action}; requires {minimum.value}.")


def assert_safe_text(text: str) -> None:
    hits = [n for n, p in INJECTION_PATTERNS if p.search(text or "")]
    if hits:
        raise SecurityBlockedError(f"Blocked unsafe input ({', '.join(hits)}).")


def redact_secrets(value: Any) -> Any:
    if isinstance(value, str):
        return SECRET_RE.sub(r"\1=[REDACTED]", value)
    if isinstance(value, dict):
        return {k: redact_secrets(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_secrets(v) for v in value]
    return value

"""Hierarchy-of-Trust Role-Based Access Control (RBAC) for Agents, Developers, and Manager."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Role(str, Enum):
    DOWNSTREAM_AGENT = "DOWNSTREAM_AGENT"
    VIEWER = "VIEWER"
    ELIGIBLE_DEV = "ELIGIBLE_DEV"
    MANAGER = "MANAGER"


ROLE_WEIGHTS: dict[Role, int] = {
    Role.DOWNSTREAM_AGENT: 0,
    Role.VIEWER: 1,
    Role.ELIGIBLE_DEV: 2,
    Role.MANAGER: 3,
}


class PermissionDeniedError(PermissionError):
    """Raised when an actor attempts a governance or control action above their privilege tier."""


@dataclass(frozen=True)
class ActorContext:
    actor_id: str
    role: Role

    @property
    def authority_weight(self) -> int:
        return ROLE_WEIGHTS[self.role]

    def require_minimum_role(self, minimum: Role, action_name: str = "perform action") -> None:
        if self.authority_weight < ROLE_WEIGHTS[minimum]:
            raise PermissionDeniedError(
                f"Actor '{self.actor_id}' (role={self.role.value}) lacks required role "
                f"'{minimum.value}' to {action_name}."
            )

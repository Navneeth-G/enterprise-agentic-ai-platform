"""Checking who is asking (architecture section 23).

Safe Query has no sign-in code of its own beyond checking a signed token from the
company's sign-in system: on the PC the stand-in (Keycloak, made-up users), at
work Microsoft Entra ID. Only the settings below change. Who is asking, and which
person is responsible, come from the token and never from the request.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

import jwt

from .reasons import Refused

_jwks: jwt.PyJWKClient | None = None


def _settings() -> tuple[str, str, str]:
    issuer = os.environ.get("SIGNIN_ISSUER", "http://localhost:8180/realms/safe-query")
    jwks = os.environ.get("SIGNIN_JWKS_URL", "http://sign-in:8080/realms/safe-query/protocol/openid-connect/certs")
    audience = os.environ.get("SIGNIN_AUDIENCE", "safe-query")
    return issuer, jwks, audience


@dataclass(frozen=True)
class Identity:
    kind: str                 # "agent" or "person"
    name: str                 # agent name, or the person's user name
    groups: tuple[str, ...] = field(default_factory=tuple)
    email: str | None = None

    def in_group(self, *groups: str) -> bool:
        return any(g in self.groups for g in groups)


def groups_of(claims: dict) -> tuple[str, ...]:
    """A person's groups. The company sign-in sends app roles as "roles", the stand-in sends "groups"."""
    names = [*(claims.get("groups") or []), *(claims.get("roles") or [])]
    return tuple(dict.fromkeys(str(n).strip("/") for n in names))


def verify(token: str | None) -> Identity:
    global _jwks
    if not token:
        raise Refused("NOT_SIGNED_IN")
    issuer, jwks_url, audience = _settings()
    try:
        if _jwks is None:
            _jwks = jwt.PyJWKClient(jwks_url, cache_keys=True, lifespan=300)
        key = _jwks.get_signing_key_from_jwt(token).key
        claims = jwt.decode(token, key, algorithms=["RS256"], audience=audience, issuer=issuer,
                            options={"require": ["exp", "iss", "aud"]})
    except Exception:
        raise Refused("NOT_SIGNED_IN", "The sign-in token is missing, expired or not valid.") from None
    if claims.get("preferred_username") and not str(claims["preferred_username"]).startswith("service-account-"):
        return Identity("person", claims["preferred_username"], groups_of(claims), claims.get("email"))
    agent = claims.get("azp") or claims.get("appid") or claims.get("client_id")
    if not agent:
        raise Refused("NOT_SIGNED_IN", "The token does not say which agent is asking.")
    return Identity("agent", agent)


def from_header(value: str | None) -> Identity:
    if not value or not value.lower().startswith("bearer "):
        raise Refused("NOT_SIGNED_IN")
    return verify(value.split(" ", 1)[1].strip())

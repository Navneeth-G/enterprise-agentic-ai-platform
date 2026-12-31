"""The secret store (architecture section 23).

Safe Query stores no credentials. A password is fetched only at the moment of
connecting and kept only in memory, never written to a file, log or trace.

On the PC the stand-in is the container's environment, filled from the local file
secrets/local.env with made-up passwords for the made-up sample databases.
At work this module reads Azure Key Vault instead (or no password at all, with a
managed identity). Only this module changes.
"""
from __future__ import annotations

import os


class SecretUnavailable(Exception):
    pass


def fetch(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise SecretUnavailable(f"secret {name!r} could not be fetched")
    return value

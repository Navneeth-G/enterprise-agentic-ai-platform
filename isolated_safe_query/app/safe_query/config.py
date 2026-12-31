"""Reads Safe Query's reviewed settings files (app/config/*.yaml).

These files change only through a reviewed step (architecture section 29).
Safe Query never writes them while it runs.
"""
from __future__ import annotations

import functools
import os
from pathlib import Path

import yaml

CONFIG_DIR = Path(os.environ.get("SAFE_QUERY_CONFIG_DIR", Path(__file__).resolve().parent.parent / "config"))


@functools.lru_cache(maxsize=None)
def load(name: str) -> dict:
    path = CONFIG_DIR / f"{name}.yaml"
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def sources() -> dict:
    return load("sources")["sources"]


def source(name: str) -> dict:
    try:
        return sources()[name]
    except KeyError:
        raise KeyError(f"unknown source {name!r}") from None


def env(name: str, default: str | None = None) -> str | None:
    return os.environ.get(name, default)

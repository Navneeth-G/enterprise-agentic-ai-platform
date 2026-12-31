"""Is each part Safe Query needs up? Looked at every minute by the front door.

Fixed rules only: each check is a real round trip, and a check that fails or takes
too long means down. The same loop removes agent records older than 90 days.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import smtplib
import threading
import time
import urllib.request
from typing import Callable

from . import audit, config, connectors, limits, records, store

log = logging.getLogger("safe_query.health")
# The storage library writes every request's headers to the log; once a minute, that hides real messages.
logging.getLogger("azure.core.pipeline.policies.http_logging_policy").setLevel(logging.WARNING)

TIMEOUT_S = 10
STALE_S = 180  # no look for this long: Safe Query itself is not answering
SECRET_NAMES = ("PASSWORD", "SECRET", "KEY", "CONNECTION")
_still_looking: dict[str, threading.Thread] = {}  # a check that hangs is not started twice


def _get(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=TIMEOUT_S) as reply:
        return reply.read()


def _ai_model() -> None:
    if os.environ.get("AI_PROVIDER", "ollama") != "ollama":
        raise RuntimeError("this AI provider has no check yet")
    url = os.environ.get("OLLAMA_URL", "http://ollama:11434")
    have = {m["name"] for m in json.loads(_get(f"{url}/api/tags"))["models"]}
    for wanted in (os.environ.get("AI_MODEL", "qwen3:8b"), os.environ.get("AI_EMBED_MODEL", "nomic-embed-text")):
        if wanted not in have and f"{wanted}:latest" not in have:
            raise RuntimeError(f"the model {wanted} is not loaded")


def _sign_in() -> None:
    _get(os.environ.get("SIGNIN_JWKS_URL", "http://sign-in:8080/realms/safe-query/protocol/openid-connect/certs"))


def _mail() -> None:
    host, port = os.environ.get("MAIL_HOST", "test-mail"), int(os.environ.get("MAIL_PORT", "1025"))
    with smtplib.SMTP(host, port, timeout=TIMEOUT_S) as server:
        code, _ = server.noop()
    if code != 250:
        raise RuntimeError(f"the mail server answered {code}")


def _audit_copies() -> None:
    conn = os.environ.get("AUDIT_BLOB_CONNECTION")
    if not conn:
        return
    from azure.storage.blob import BlobServiceClient

    looked_at = BlobServiceClient.from_connection_string(conn).get_container_client(audit.COPY_CONTAINER)
    # Only look. _container() tries to create it every time, which the storage library logs as an error.
    if not looked_at.exists() and not audit._container().exists():
        raise RuntimeError("the store for audit copies is missing")


def checks() -> dict[str, Callable[[], None]]:
    found = {"AI model": _ai_model, "sign-in service": _sign_in, "mail service": _mail,
             "audit copy store": _audit_copies}
    for name, settings in config.sources().items():
        found[settings.get("description", name)] = lambda name=name: connectors.get(name).verify_login()
    return found


def _detail(exc: BaseException) -> str:
    text = str(exc)
    for name, value in os.environ.items():
        if len(value) >= 4 and any(word in name for word in SECRET_NAMES):
            text = text.replace(value, "***")
    return f"{type(exc).__name__}: {text[:200]}"


def _look(found: dict[str, Callable[[], None]]) -> dict[str, str]:
    """Every check at the same time. Gives each part's error, or "" when it is up."""
    results: dict[str, str] = {}

    def run(part: str, check: Callable[[], None]) -> None:
        try:
            check()
            results[part] = ""
        except Exception as exc:
            results[part] = _detail(exc)

    threads = {}
    for part, check in found.items():
        previous = _still_looking.get(part)
        if previous is not None and previous.is_alive():
            continue
        threads[part] = threading.Thread(target=run, args=(part, check), daemon=True, name=f"sq-health-{part}")
        _still_looking[part] = threads[part]
        threads[part].start()
    end = time.monotonic() + TIMEOUT_S
    for thread in threads.values():
        thread.join(max(0.0, end - time.monotonic()))
    late = f"TimeoutError: no answer in {TIMEOUT_S} seconds"
    return {part: results.get(part, late) for part in found}


def check_once() -> list[dict]:
    found = _look(checks())
    for part, detail in found.items():
        up = not detail
        before = store.one("SELECT up FROM part_state WHERE part = %s", (part,))
        if before is None or before["up"] != up:
            store.execute("INSERT INTO part_changes (part, up, detail) VALUES (%s,%s,%s)", (part, up, detail))
        store.execute(
            "INSERT INTO part_state (part, up, detail, checked_at, since) VALUES (%s,%s,%s,now(),now()) "
            "ON CONFLICT (part) DO UPDATE SET up = EXCLUDED.up, detail = EXCLUDED.detail, "
            "checked_at = EXCLUDED.checked_at, "
            "since = CASE WHEN part_state.up = EXCLUDED.up THEN part_state.since ELSE EXCLUDED.since END",
            (part, up, detail))
    return [p for p in latest() if p["part"] in found]


def latest() -> list[dict]:
    return store.query("SELECT part, up, detail, checked_at, since FROM part_state ORDER BY part")


def summary(parts: list[dict] | None = None) -> dict:
    """One sentence a person with no training understands."""
    parts = latest() if parts is None else parts
    now = dt.datetime.now(dt.timezone.utc)
    fresh = [p for p in parts if (now - p["checked_at"]).total_seconds() <= STALE_S]
    if not fresh:
        return {"ok": False, "sentence": "Safe Query is not answering."}
    down = [p["part"] for p in fresh if not p["up"]]
    if not down:
        return {"ok": True, "sentence": "All is well. Safe Query is answering."}
    named = " and the ".join(down)
    verb, them = ("is", "it is") if len(down) == 1 else ("are", "they are")
    return {"ok": False,
            "sentence": f"The {named} {verb} not reachable. Some questions will fail until {them} back."}


def loop(stop_event: threading.Event) -> None:
    dropped_on = None
    while not stop_event.is_set():
        try:
            check_once()
            today = dt.date.today()
            if dropped_on != today:
                records.drop_old()
                dropped_on = today
        except Exception:
            log.exception("the health look failed")
        stop_event.wait(limits.get("*", "*", "health_every_s"))


def start_loop() -> threading.Event:
    stop_event = threading.Event()
    threading.Thread(target=loop, args=(stop_event,), daemon=True, name="sq-health").start()
    return stop_event

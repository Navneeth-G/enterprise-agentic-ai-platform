"""The contract: what Safe Query takes and gives back (architecture sections 9, 10 and 25).

It has a version number. If it changes, users are told first.
"""
from __future__ import annotations

import datetime as dt
import decimal
import uuid
from typing import Any

from pydantic import BaseModel, Field, model_validator

from . import config, limits, templates
from .reasons import REASONS

VERSION = "1.0.0"

STATUSES = {
    "answered": "Here is the answer.",
    "need_more_info": "The request isn't clear. It says what to clarify.",
    "running": "It takes long. Ask again later with the job number.",
    "waiting_for_approval": "Part 2: a change is waiting for people to approve it.",
    "refused": "Not allowed, with the reason.",
    "expired": "Part 2: not enough people approved in time.",
    "stopped": "A person, the time limit, or the stop-everything switch stopped it, with the reason.",
    "failed": "It couldn't be done, with the reason in plain words.",
}


class AskRequest(BaseModel):
    """Input 1, the request. Who is asking comes from the sign-in, never from here."""

    question: str | None = Field(None, max_length=4000, description="Plain words. Needed unless a template is named.")
    template: str | None = Field(None, description=f"One of: {', '.join(templates.TEMPLATES)}")
    values: dict[str, Any] = Field(default_factory=dict, description="The template's values, e.g. {'table': 'dbo.TRADES'}")
    why: str = Field(..., min_length=3, max_length=1000, description="Saved in the audit log and shown to approvers")
    source: str | None = Field(None, description="If missing, Safe Query looks for the right one")
    tables: list[str] = Field(default_factory=list, description="Tables the asking agent names, if any")
    page: int | None = Field(None, ge=1, description="For long answers about structure")
    want_summary: bool = Field(False, description="Templates: also a plain-words summary from the Explainer")

    @model_validator(mode="after")
    def _question_or_template(self):
        if not (self.question and self.question.strip()) and not self.template:
            raise ValueError("a question or a template is needed")
        return self


class GovernedResult(BaseModel):
    """Safe Query's reply at the end of every request."""

    contract_version: str = VERSION
    status: str
    job_id: str
    rows: list[dict[str, Any]] = Field(default_factory=list)
    summary: str | None = None
    query: str | None = None
    tables_used: list[str] = Field(default_factory=list)
    masked_columns: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    reason_code: str | None = None
    reason: str | None = None
    next_page: int | None = None
    would_be_rows: int | None = None          # TOO_BIG: how many rows it would have been
    clarify: str | None = None                # need_more_info: what to clarify
    hidden: list[str] = Field(default_factory=list)  # definitions: what the scan hid
    notes: list[str] = Field(default_factory=list)


def plain(value: Any) -> Any:
    """Values as JSON can carry them."""
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (bytes, bytearray)):
        return "<binary>"
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    return value


def rows_as_dicts(columns: list[str], rows: list) -> list[dict]:
    out = []
    for row in rows:
        if isinstance(row, dict):
            out.append(plain(row))
        else:
            out.append({c: plain(v) for c, v in zip(columns, row)})
    return out


def describe() -> dict:
    d = limits.defaults()
    c = limits.ceilings()
    return {
        "name": "Safe Query",
        "version": VERSION,
        "what_it_needs": "A company identity (signed token), a role given by the manager, and a request: "
                         "what, why, and which source.",
        "actions": {"ask": "POST /v1/ask", "check": "GET /v1/jobs/{job_id}", "get": "GET /v1/jobs/{job_id}/result",
                    "stop": "POST /v1/jobs/{job_id}/stop", "report": "POST /v1/jobs/{job_id}/report"},
        "mcp": "/mcp (tools: ask, check, get, stop, report, and one tool per template)",
        "templates": list(templates.TEMPLATES),
        "sources": sorted(config.sources()),
        "statuses": STATUSES,
        "reason_codes": REASONS,
        "limits": {"record_rows": d["record_rows"], "summary_rows": d["summary_rows"],
                   "structure_page": d["structure_page"], "job_number_after_s": d["quick_wait_s"],
                   "stopped_after_s": d["time_limit_s"], "ceiling_rows": c["record_rows"]},
        "promises": ["Never more than the role allows", "Private values always hidden", "Every request recorded",
                     "The same behaviour for every source"],
        "never": ["Changes data unless the role allows it and approvals are in (part 2)",
                  "Returns large amounts of data", "Shows private values", "Moves or copies data between systems",
                  "Runs code written by an AI", "Changes its own rules while it runs", "Stores credentials",
                  "Writes reports or makes business decisions",
                  "Sends data anywhere except back to the agent that asked"],
    }

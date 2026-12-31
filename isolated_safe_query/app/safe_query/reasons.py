"""Reason codes (architecture section 10). Part of the contract (section 25).

A person reads the words. A program acts on the code.
"""
from __future__ import annotations

REASONS: dict[str, str] = {
    # guardrails (section 16)
    "PARSE_FAILED": "The query could not be read and understood, so it could not be checked.",
    "MULTIPLE_COMMANDS": "Only one command is allowed per request.",
    "NOT_READ_ONLY": "The query does more than this agent's role allows. This role may only read.",
    "FUNCTION_NOT_ALLOWED": "The query uses a function that is not on the allowed list.",
    "TABLE_NOT_ALLOWED": "The query uses a table this agent may not reach.",
    "UNKNOWN_TABLE": "The query names a table that does not exist.",
    "UNKNOWN_COLUMN": "The query names a column that does not exist.",
    "SELECT_STAR": "Every column must be named. 'SELECT *' is not allowed.",
    "LIMIT_NOT_SUPPORTED": "This kind of row limit is not allowed. Use a plain number of rows.",
    "TOO_HEAVY": "The query is needlessly heavy for the database. Make it lighter.",
    "CHECK_FAILED": "A safety check could not be completed, so the answer is no.",
    "PII_CHECK_FAILED": "The private data check could not be completed, so no data is returned.",
    "AUDIT_UNAVAILABLE": "The audit log could not be written, so the request did not run.",
    "SCAN_FAILED": "The definition could not be scanned for secrets, so it is not returned.",
    "UNKNOWN_TEMPLATE": "There is no ready-made template with this name.",
    "STOPPED": "The request was stopped.",
    "FAIR_USE_LIMIT": "This team has used its fair share of requests for now. Try again later.",
    "UNKNOWN_JOB": "There is no job with this number for this agent.",
    "RESULT_EXPIRED": "The result is no longer kept. Ask again.",
    "MODEL_UNAVAILABLE": "The AI model is unavailable. Ready-made templates still work.",
    "BAD_REQUEST": "The request is missing something it needs.",
    "INTERNAL_ERROR": "Something went wrong inside Safe Query. It was recorded.",
    "NO_GOOD_QUERY": "Safe Query could not write a query that passed every check in 3 tries.",
    "QUERY_NOT_RIGHT": "The Query checker found that the query does not answer the request.",
    "RESULT_NOT_RIGHT": "The Result checker found that the result does not make sense.",
    "WRITER_UNUSABLE": "The Query writer did not answer in the agreed shape.",
    "NO_QUERY": "The Query writer did not write a query.",
    "UNKNOWN_SUGGESTION": "There is no label suggestion with this number.",
    "ALREADY_DECIDED": "A person already decided this.",
    "UNKNOWN_REPORT": "There is no report with this number from this agent.",
    "LEFT_BEHIND": "Safe Query restarted during this request and could not pick it up. Please ask again.",
    "NOT_ALLOWED": "You are signed in, but your role may not do this.",
    "CONTINUE_LIMIT": "Continue was already pressed as often as allowed for this query.",
    "NOT_RUNNING": "This request is not running any more.",
    "REASON_NEEDED": "A short reason is needed.",
    "SWITCH_ABOVE_LOGIN": "This switch can't give more power than the database login has.",
    "SWITCHED_OFF": "This is switched off for this agent and source on the settings page.",
    "NO_CONDITION": "An update or delete must say exactly which rows it touches.",
    "REJECTED": "Part 2: an approver rejected the change.",
    "CHANGE_MISMATCH": "Part 2: a different number of rows would have changed than the preview said, so everything was undone.",
    "BACKUP_FAILED": "Part 2: the backup could not be taken, so the change did not run.",
    "BACKUP_GONE": "This backup was deleted after it expired.",
    "UNKNOWN_BACKUP": "There is no backup with this number.",
    "NOT_AN_APPROVER": "You are not on the approvers list for this change.",
    "SELF_APPROVAL": "Nobody can approve their own request.",
    "QUERY_CHANGED": "The change was rewritten after you saw it. Please look at it again.",
    "ALREADY_APPROVED": "You already decided on this change.",
    "NOT_WAITING": "This change is not waiting for approvals.",
    # limits and results (section 10)
    "TOO_BIG": "The answer would be too big. Ask for a summary or a smaller range.",
    "LIMIT_ABOVE_CEILING": "A limit can't be set above its ceiling.",
    # access (sections 23, 25)
    "NOT_SIGNED_IN": "The caller is not signed in.",
    "SOURCE_NOT_ALLOWED": "This agent may not use this source.",
    "UNKNOWN_SOURCE": "There is no source with this name.",
    # running (sections 20, 28)
    "TIME_LIMIT": "The query took longer than its time limit and was stopped.",
    "DATABASE_ERROR": "The database could not run the query.",
    "SOURCE_UNAVAILABLE": "The database could not be reached.",
    "LOGIN_TOO_POWERFUL": "The database login can do more than its role, so the connector refuses to start.",
}


def describe(code: str) -> str:
    return REASONS.get(code, code)


class Refused(Exception):
    """A request that ends with a reason code. Carries plain words for people."""

    def __init__(self, code: str, detail: str | None = None):
        self.code = code
        self.detail = detail or describe(code)
        super().__init__(f"{code}: {self.detail}")

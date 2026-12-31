"""A fixed rule on the Explainer's words: every figure in them must be one it was given.

A small model fills gaps with numbers that look right. A figure that was not in what the agent
was shown is not passed on: the caller uses fixed sentences, or no summary.
Figures written as words ("three desks") are not checked.
"""
from __future__ import annotations

import json
import re
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

WITH_COMMAS = re.compile(r"(?<![\d.])\d{1,3}(?:,\d{3})+(?:\.\d+)?")
FIGURE = re.compile(rf"{WITH_COMMAS.pattern}|\d+(?:\.\d+)?")
PLAIN = re.compile(r"\d+(?:\.\d+)?")


def _number(written: str) -> Decimal:
    return Decimal(written.replace(",", ""))


def made_up_figures(text: str, given: Any) -> list[str]:
    """The figures in the text that are nowhere in what was given, as written. A rounded figure counts as given."""
    seen = given if isinstance(given, str) else json.dumps(given, default=str, ensure_ascii=False)
    # "1,250" in a result is one figure; "IN (100,200)" in a query is two: keep both readings
    known = {_number(f) for pattern in (PLAIN, WITH_COMMAS) for f in pattern.findall(seen)}
    out = []
    for written in FIGURE.findall(text):
        value = _number(written)
        step = Decimal(1).scaleb(value.as_tuple().exponent)  # as many decimals as written
        if value not in known and not any(k.quantize(step, ROUND_HALF_UP) == value
                                          for k in known if k.as_tuple().exponent < step.as_tuple().exponent):
            out.append(written)
    return out


def names(text: str, who: str) -> bool:
    """Whether the text says who: a story that doesn't is answering the question instead of telling."""
    plain = lambda s: re.sub(r"[\W_]+", "", s).lower()  # noqa: E731
    return plain(who) in plain(text)

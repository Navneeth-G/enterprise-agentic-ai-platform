"""Finding private values in text, with Microsoft Presidio (architecture section 18).

Used by step 6 (the final PII check), for error messages, for the request text in
records, for summaries and for definitions. It can miss things, so it is a safety
net, not a guarantee: the masking inside the query (step 3) is the main lock.
If the check itself fails, the caller gets no data at all.
"""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field

MASK = "***"

ENTITIES = ["EMAIL_ADDRESS", "PHONE_NUMBER", "PERSON", "CREDIT_CARD", "IBAN_CODE", "IP_ADDRESS",
            "US_SSN", "UK_NHS", "CRYPTO", "US_BANK_NUMBER", "US_PASSPORT"]
SCORE = 0.4  # my call: Presidio's phone and name findings start around 0.4
_QUOTES = str.maketrans({"'": " ", "\"": " ", "`": " ", "[": " ", "]": " "})

_engine = None
_lock = threading.Lock()


class PiiCheckFailed(Exception):
    pass


def engine():
    global _engine
    with _lock:
        if _engine is None:
            from presidio_analyzer import AnalyzerEngine
            from presidio_analyzer.nlp_engine import NlpEngineProvider
            from presidio_analyzer.predefined_recognizers import PhoneRecognizer

            provider = NlpEngineProvider(nlp_configuration={
                "nlp_engine_name": "spacy",
                "models": [{"lang_code": "en", "model_name": "en_core_web_lg"}],
            })
            analyzer = AnalyzerEngine(nlp_engine=provider.create_engine(), supported_languages=["en"])
            # European phone numbers too, not only the default regions.
            analyzer.registry.remove_recognizer("PhoneRecognizer")
            analyzer.registry.add_recognizer(PhoneRecognizer(
                supported_regions=("US", "GB", "DE", "FR", "NL", "BE", "IE", "ES", "IT", "CH", "IN", "CA")))
            _engine = analyzer
        return _engine


def find(text: str) -> list:
    try:
        # Quotes hide names from the language model; replace them with spaces (same length, same positions).
        plain = text.translate(_QUOTES)
        return engine().analyze(text=plain, language="en", entities=ENTITIES, score_threshold=SCORE)
    except Exception as exc:
        raise PiiCheckFailed(type(exc).__name__) from None


_CODE = re.compile(r"[A-Z0-9_\-]{2,12}")


def _is_code(text: str) -> bool:
    return bool(_CODE.fullmatch(text.strip()))


def mask_text(text: str) -> tuple[str, list[str]]:
    """Text with every private value found replaced by ***, and the kinds found."""
    if not text or not text.strip() or text == MASK:
        return text, []
    findings = find(text)
    if _is_code(text):
        # A single word in capitals, like BRENT or EURUSD, is a code; the name model mistakes it for a name.
        findings = [f for f in findings if f.entity_type != "PERSON"]
    if not findings:
        return text, []
    spans = sorted(((f.start, f.end, f.entity_type) for f in findings), key=lambda s: (s[0], -s[1]))
    merged: list[list] = []
    for start, end, kind in spans:
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
            merged[-1][2].add(kind)
        else:
            merged.append([start, end, {kind}])
    out, last, kinds = [], 0, set()
    for start, end, ks in merged:
        out.append(text[last:start])
        out.append(MASK)
        last = end
        kinds |= ks
    out.append(text[last:])
    return "".join(out), sorted(kinds)


@dataclass
class FinalCheck:
    rows: list[list]
    masked_cells: int = 0
    kinds: list[str] = field(default_factory=list)
    columns_touched: list[str] = field(default_factory=list)


def final_check(columns: list[str], rows: list[tuple]) -> FinalCheck:
    """Step 6: hide anything private that slipped through, cell by cell."""
    seen: dict[str, tuple[str, list[str]]] = {}
    out_rows, count, kinds, touched = [], 0, set(), set()
    for row in rows:
        new = []
        for name, value in zip(columns, row):
            if isinstance(value, str) and value != MASK:
                if value not in seen:
                    seen[value] = mask_text(value)
                masked, found = seen[value]
                if found:
                    count += 1
                    kinds |= set(found)
                    touched.add(name)
                new.append(masked)
            else:
                new.append(value)
        out_rows.append(new)
    return FinalCheck(out_rows, count, sorted(kinds), sorted(touched))

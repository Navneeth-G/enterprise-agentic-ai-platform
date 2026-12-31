"""Version-Aware Exact + Canonical + Semantic Paraphrase Query Cache.

Eliminates redundant work both when:
1. The exact same question is asked 1,000 times (`exact_or_canonical_hit`), AND
2. The same question is asked in DIFFERENT wording/styles (`semantic_paraphrase_hit`, e.g.
   "Where are the margin trade tables?" vs "Which tables hold margin trades?").

Every entry is scoped to `(active_snapshot_version, operation, session_fingerprint)` so
promoting or rolling back a snapshot invalidates stale answers atomically.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import threading
import time
from collections import Counter, OrderedDict
from typing import Any

CONVERSATIONAL_STOPWORDS = {
    "what", "where", "which", "who", "whom", "whose", "when", "why", "how",
    "is", "are", "was", "were", "be", "been", "being", "do", "does", "did",
    "can", "could", "should", "would", "will", "shall", "may", "might",
    "you", "your", "me", "my", "we", "our", "us", "i", "please", "tell",
    "show", "give", "find", "look", "looking", "explain", "describe", "list",
    "the", "a", "an", "of", "in", "on", "at", "to", "for", "with", "from",
    "about", "related", "associated", "belong", "belongs", "hold", "holds",
    "store", "stores", "have", "has", "there", "this", "that", "these", "those",
    "thing", "stuff", "meaning", "mean", "means", "need", "know", "get",
}


def _stem_token(tok: str) -> str:
    if len(tok) > 4 and tok.endswith("ies"):
        return tok[:-3] + "y"
    if len(tok) > 4 and tok.endswith("s") and not tok.endswith("ss"):
        return tok[:-1]
    return tok


def extract_semantic_intent_tokens(text: str) -> list[str]:
    raw_tokens = re.findall(r"[a-zA-Z0-9_.\-]{2,}", (text or "").lower())
    meaningful = [
        _stem_token(t)
        for t in raw_tokens
        if t not in CONVERSATIONAL_STOPWORDS and _stem_token(t) not in CONVERSATIONAL_STOPWORDS
    ]
    return meaningful or raw_tokens


class VersionedQueryCache:
    """Thread-safe O(1) Canonical + Cosine Semantic Paraphrase LRU Cache."""

    def __init__(
        self,
        max_entries: int = 2048,
        ttl_seconds: int = 3600,
        semantic_similarity_threshold: float = 0.80,
    ):
        self.max_entries = max_entries
        self.ttl_seconds = ttl_seconds
        self.semantic_threshold = semantic_similarity_threshold
        self._lock = threading.RLock()
        # key -> (expires_at, scope_prefix, token_counter, uppercase_identifiers, payload)
        self._store: OrderedDict[
            str, tuple[float, str, Counter[str], set[str], dict[str, Any]]
        ] = OrderedDict()
        self.hits = 0
        self.semantic_hits = 0
        self.misses = 0

    @staticmethod
    def _extract_raw_query_text(query_payload: Any) -> str:
        if isinstance(query_payload, str):
            return query_payload
        if isinstance(query_payload, dict):
            return " ".join(str(v) for v in query_payload.values() if v is not None)
        return str(query_payload)

    @classmethod
    def build_key(
        cls,
        snapshot_version: str | None,
        operation: str,
        query_payload: Any,
        session_fingerprint: str = "",
    ) -> str:
        raw_text = cls._extract_raw_query_text(query_payload)
        canonical_tokens = sorted(set(extract_semantic_intent_tokens(raw_text)))
        extra_meta = ""
        if isinstance(query_payload, dict):
            extra_meta = json.dumps(
                {k: v for k, v in query_payload.items() if k not in {"intent", "message", "term"}},
                sort_keys=True,
            )
        canonical_sig = f"{' '.join(canonical_tokens)}|{extra_meta}|{session_fingerprint}"
        digest = hashlib.sha256(canonical_sig.encode("utf-8")).hexdigest()[:20]
        return f"kbcache:{snapshot_version or 'none'}:{operation}:{digest}"

    def get(self, key: str, raw_query_text: str = "") -> dict[str, Any] | None:
        now = time.monotonic()
        scope_prefix = ":".join(key.split(":")[:3])  # kbcache:<ver>:<op>

        with self._lock:
            # 1. O(1) Exact or Canonical Intent Key Hit
            entry = self._store.get(key)
            if entry is not None:
                expires_at, _, _, _, val = entry
                if now <= expires_at:
                    self._store.move_to_end(key)
                    self.hits += 1
                    return self._stamp_hit(val, key, "canonical_intent_hit", 1.0)
                self._store.pop(key, None)

            # 2. Semantic Paraphrase Similarity Scan within same (version, operation) scope
            if raw_query_text:
                q_toks = Counter(extract_semantic_intent_tokens(raw_query_text))
                q_norm = math.sqrt(sum(v * v for v in q_toks.values()))
                q_acronyms = set(re.findall(r"\b[A-Z0-9_]{3,}\b", raw_query_text))
                if q_norm > 0:
                    best_score = 0.0
                    best_key: str | None = None
                    best_val: dict[str, Any] | None = None
                    for cand_key, (exp_t, cand_scope, cand_vec, cand_acrs, cand_val) in self._store.items():
                        if exp_t < now or cand_scope != scope_prefix:
                            continue
                        # Never conflate two queries asking about DIFFERENT explicit uppercase identifiers/tables!
                        if q_acronyms != cand_acrs and (q_acronyms or cand_acrs):
                            continue
                        dot = sum(q_toks[t] * cand_vec.get(t, 0) for t in q_toks)
                        c_norm = math.sqrt(sum(v * v for v in cand_vec.values())) or 1.0
                        cos = dot / (q_norm * c_norm)
                        if cos >= self.semantic_threshold and cos > best_score:
                            best_score = cos
                            best_key = cand_key
                            best_val = cand_val
                    if best_key and best_val is not None:
                        self._store.move_to_end(best_key)
                        self.hits += 1
                        self.semantic_hits += 1
                        return self._stamp_hit(
                            best_val, best_key, "semantic_paraphrase_hit", round(best_score, 3)
                        )

            self.misses += 1
            return None

    def set(self, key: str, value: dict[str, Any], raw_query_text: str = "") -> None:
        scope_prefix = ":".join(key.split(":")[:3])
        tok_vec = Counter(extract_semantic_intent_tokens(raw_query_text))
        acronyms = set(re.findall(r"\b[A-Z0-9_]{3,}\b", raw_query_text))
        with self._lock:
            value["cache_telemetry"] = {
                "cache_hit": False,
                "match_type": "fresh_compile",
                "cache_key": key,
            }
            payload = json.loads(json.dumps(value))
            self._store[key] = (
                time.monotonic() + self.ttl_seconds,
                scope_prefix,
                tok_vec,
                acronyms,
                payload,
            )
            self._store.move_to_end(key)
            while len(self._store) > self.max_entries:
                self._store.popitem(last=False)

    @staticmethod
    def _stamp_hit(val: dict[str, Any], key: str, match_type: str, similarity: float) -> dict[str, Any]:
        cached_copy = json.loads(json.dumps(val))
        cached_copy["cache_telemetry"] = {
            "cache_hit": True,
            "match_type": match_type,
            "similarity": similarity,
            "cache_key": key,
            "llm_tokens_spent_this_call": 0,
            "disk_reads_this_call": 0,
        }
        return cached_copy

    def clear(self) -> None:
        with self._lock:
            self._store.clear()

    def stats(self) -> dict[str, Any]:
        with self._lock:
            total = self.hits + self.misses
            return {
                "entries_cached": len(self._store),
                "max_entries": self.max_entries,
                "hits": self.hits,
                "semantic_paraphrase_hits": self.semantic_hits,
                "misses": self.misses,
                "hit_rate_pct": round((self.hits / total) * 100.0, 1) if total else 0.0,
            }

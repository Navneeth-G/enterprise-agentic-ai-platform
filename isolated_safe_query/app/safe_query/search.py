"""Finding texts by meaning, with a small second model in Ollama.

Nothing leaves the PC. The model only turns text into numbers; it decides nothing.
Used to pick past examples and, when the list is long, the tables to read.
"""
from __future__ import annotations

import functools
import math
import os
from typing import Literal

from . import agents

PREFIX = {"query": "search_query: ", "document": "search_document: "}  # what the model was trained with
_documents: dict[str, list[float]] = {}  # the same examples and table descriptions come back often


@functools.lru_cache(maxsize=1)
def _model():
    from langchain_ollama import OllamaEmbeddings

    return OllamaEmbeddings(model=os.environ.get("AI_EMBED_MODEL", "nomic-embed-text"),
                            base_url=os.environ.get("OLLAMA_URL", "http://ollama:11434"),
                            client_kwargs={"timeout": float(os.environ.get("AI_TIMEOUT_S", "180"))})


def embed(texts: list[str], kind: Literal["query", "document"]) -> list[list[float]]:
    try:
        if kind == "query":
            return [_model().embed_query(PREFIX[kind] + t) for t in texts]
        new = [t for t in dict.fromkeys(texts) if t not in _documents]
        if new:
            vectors = _model().embed_documents([PREFIX[kind] + t for t in new])
            _documents.update(zip(new, vectors))
        return [_documents[t] for t in texts]
    except Exception as exc:
        raise agents.ModelUnavailable(f"the search model is not available: {type(exc).__name__}") from exc


def closest(request: str, texts: list[str], k: int, at_least: float = 0.0) -> list[int]:
    """The positions of the texts closest in meaning to the request, best first."""
    if not texts:
        return []
    [asked] = embed([request], "query")
    scored = sorted(((_cosine(asked, v), i) for i, v in enumerate(embed(texts, "document"))),
                    key=lambda pair: (-pair[0], pair[1]))
    return [i for score, i in scored[:k] if score >= at_least]


def _cosine(a: list[float], b: list[float]) -> float:
    size = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b)) / size if size else 0.0

"""Cross-encoder reranking. Scores are raw logits from an MS-MARCO cross-encoder; we expose both the
logit and a calibrated relevance probability (sigmoid), which feeds the evidence-quality rubric."""

from __future__ import annotations

import logging
import threading
from functools import lru_cache
from typing import Protocol

from app.ai.embeddings.providers import sigmoid
from app.ai.text import content_terms
from app.core.config import get_settings

log = logging.getLogger(__name__)


class Reranker(Protocol):
    name: str

    def score(self, query: str, passages: list[str]) -> list[float]:
        """Return relevance probabilities in [0, 1], one per passage."""
        ...


class CrossEncoderReranker:
    _lock = threading.Lock()

    def __init__(self, model: str) -> None:
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        self.name = model
        with self._lock:
            self._m = TextCrossEncoder(model_name=model, cache_dir=get_settings().model_cache_dir)

    def score(self, query: str, passages: list[str]) -> list[float]:
        if not passages:
            return []
        logits = list(self._m.rerank(query, passages, batch_size=16))
        return [sigmoid(float(x)) for x in logits]


class LexicalReranker:
    """Deterministic fallback (no model): query-term coverage with a length prior. Used in tests and
    when RERANKER_PROVIDER=none. Labelled as lexical in the Retrieval Inspector."""

    name = "lexical-coverage"

    def score(self, query: str, passages: list[str]) -> list[float]:
        q = set(content_terms(query))
        if not q:
            return [0.0] * len(passages)
        out = []
        for p in passages:
            terms = content_terms(p)
            pset = set(terms)
            coverage = len(q & pset) / len(q)
            density = sum(1 for t in terms if t in q) / max(len(terms), 1)
            out.append(min(1.0, 0.85 * coverage + 0.15 * min(1.0, density * 5)))
        return out


@lru_cache(maxsize=2)
def get_reranker(provider: str | None = None, model: str | None = None) -> Reranker:
    s = get_settings()
    provider = provider or s.reranker_provider
    if provider == "fastembed":
        try:
            return CrossEncoderReranker(model or s.reranker_model)
        except Exception:  # noqa: BLE001 - model download failure shouldn't take retrieval down
            log.exception("reranker_load_failed_falling_back_to_lexical")
    return LexicalReranker()

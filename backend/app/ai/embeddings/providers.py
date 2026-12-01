"""Embedding provider abstraction.

- fastembed (default): Hugging Face models exported to ONNX, CPU-friendly, no torch.
- sentence-transformers: optional (pip install .[torch]); supports GPU via EMBEDDING_DEVICE=cuda/mps.
- openai: API embeddings (text-embedding-3-small, dims configurable).
- hash: deterministic feature-hashing embeddings. Zero downloads; used by the test-suite and as an
  offline fallback. It is lexical, not semantic, and is labelled as such in the UI.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import Protocol

import httpx
import numpy as np

from app.ai.text import content_terms
from app.core.config import get_settings

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class EmbeddingModelInfo:
    provider: str
    model: str
    dim: int
    description: str
    semantic: bool = True


CATALOG: list[EmbeddingModelInfo] = [
    EmbeddingModelInfo("fastembed", "BAAI/bge-small-en-v1.5", 384, "Default. 67 MB, fast on CPU, English"),
    EmbeddingModelInfo("fastembed", "sentence-transformers/all-MiniLM-L6-v2", 384, "90 MB, general purpose"),
    EmbeddingModelInfo("fastembed", "BAAI/bge-base-en-v1.5", 768, "210 MB, higher quality, slower"),
    EmbeddingModelInfo(
        "fastembed",
        "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
        384,
        "Multilingual, 220 MB",
    ),
    EmbeddingModelInfo("sentence-transformers", "BAAI/bge-small-en-v1.5", 384, "Requires the [torch] extra"),
    EmbeddingModelInfo("openai", "text-embedding-3-small", 1536, "Requires OPENAI_API_KEY"),
    EmbeddingModelInfo("hash", "hash-lexical-384", 384, "Offline lexical fallback (not semantic)", False),
]


class Embedder(Protocol):
    provider: str
    model: str
    dim: int

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...
    def embed_query(self, text: str) -> list[float]: ...


def _normalize(m: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return m / norms


class HashEmbedder:
    provider = "hash"

    def __init__(self, model: str = "hash-lexical-384", dim: int = 384) -> None:
        self.model, self.dim = model, dim

    def _vec(self, text: str) -> np.ndarray:
        v = np.zeros(self.dim, dtype=np.float32)
        terms = content_terms(text)
        feats = terms + [f"{a}_{b}" for a, b in zip(terms, terms[1:], strict=False)]
        for f in feats:
            h = hash_bytes(f)
            v[h % self.dim] += 1.0 if (h >> 20) & 1 else -1.0
        n = np.linalg.norm(v)
        return v / n if n else v

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t).tolist() for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vec(text).tolist()


def hash_bytes(s: str) -> int:
    # stable across processes (unlike built-in hash())
    h = 2166136261
    for b in s.encode():
        h = ((h ^ b) * 16777619) & 0xFFFFFFFF
    return h


class FastEmbedEmbedder:
    provider = "fastembed"
    _lock = threading.Lock()

    def __init__(self, model: str, dim: int) -> None:
        from fastembed import TextEmbedding

        s = get_settings()
        self.model, self.dim = model, dim
        with self._lock:
            t0 = time.perf_counter()
            self._m = TextEmbedding(model_name=model, cache_dir=s.model_cache_dir, threads=None)
            log.info(
                "embedding_model_loaded", extra={"model": model, "ms": int((time.perf_counter() - t0) * 1000)}
            )

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        bs = get_settings().embedding_batch_size
        return [v.tolist() for v in self._m.embed(texts, batch_size=bs)]

    def embed_query(self, text: str) -> list[float]:
        return next(iter(self._m.query_embed(text))).tolist()


class SentenceTransformersEmbedder:
    provider = "sentence-transformers"

    def __init__(self, model: str, dim: int) -> None:
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as e:  # pragma: no cover
            raise RuntimeError("sentence-transformers not installed: pip install '.[torch]'") from e
        s = get_settings()
        self.model, self.dim = model, dim
        self._m = SentenceTransformer(model, device=s.embedding_device, cache_folder=s.model_cache_dir)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        bs = get_settings().embedding_batch_size
        return self._m.encode(texts, batch_size=bs, normalize_embeddings=True).tolist()

    def embed_query(self, text: str) -> list[float]:
        return self._m.encode([text], normalize_embeddings=True)[0].tolist()


class OpenAIEmbedder:
    provider = "openai"

    def __init__(self, model: str, dim: int) -> None:
        s = get_settings()
        if not s.openai_api_key:
            raise RuntimeError("OPENAI_API_KEY is required for OpenAI embeddings")
        self.model, self.dim = model, dim
        self._client = httpx.Client(
            base_url=s.openai_base_url, headers={"Authorization": f"Bearer {s.openai_api_key}"}, timeout=60
        )

    def _embed(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), 96):
            r = self._client.post(
                "/embeddings", json={"model": self.model, "input": texts[i : i + 96], "dimensions": self.dim}
            )
            r.raise_for_status()
            out.extend(d["embedding"] for d in sorted(r.json()["data"], key=lambda d: d["index"]))
        return out

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self._embed(texts)

    def embed_query(self, text: str) -> list[float]:
        return self._embed([text])[0]


@lru_cache(maxsize=4)
def get_embedder(provider: str, model: str, dim: int) -> Embedder:
    if provider == "fastembed":
        return FastEmbedEmbedder(model, dim)
    if provider == "sentence-transformers":
        return SentenceTransformersEmbedder(model, dim)
    if provider == "openai":
        return OpenAIEmbedder(model, dim)
    if provider == "hash":
        return HashEmbedder(model, dim)
    raise ValueError(f"Unknown embedding provider {provider}")


def default_embedding() -> tuple[str, str, int]:
    s = get_settings()
    return s.embedding_provider, s.embedding_model, s.embedding_dimensions


def cosine_matrix(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return _normalize(a) @ _normalize(b).T


def sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


def warm_up_models() -> None:
    """Load (and on first run download) the default embedding and reranker models in a background thread so the
    first user request does not pay the model-loading cost. No-op for the deterministic test providers."""
    s = get_settings()
    if s.environment == "test":
        return

    def _run() -> None:
        try:
            if s.embedding_provider in ("fastembed", "sentence-transformers"):
                get_embedder(*default_embedding()).embed_query("warm-up")
            if s.reranker_provider == "fastembed":
                from app.ai.reranking.reranker import get_reranker

                get_reranker().score("warm-up", ["warm-up"])
            log.info("models_warmed_up")
        except Exception:  # noqa: BLE001 - warm-up is best effort
            log.warning("model_warm_up_failed", exc_info=True)

    threading.Thread(target=_run, name="model-warm-up", daemon=True).start()

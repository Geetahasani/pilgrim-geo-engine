"""Embeddings: Gemini (free) with a local sentence-transformers fallback. Vectors are L2-normalised."""
from __future__ import annotations

import logging

import numpy as np

from geo import config
from geo.llm import LLMError, embedder

log = logging.getLogger(__name__)
_local_model = None


def _local(texts: list[str]) -> list[list[float]]:
    global _local_model
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError as exc:  # optional heavy dependency
        raise RuntimeError("No Gemini key and sentence-transformers not installed: pip install sentence-transformers") from exc
    if _local_model is None:
        name = config.models()["utility"]["embeddings"].get("fallback_local", "sentence-transformers/all-MiniLM-L6-v2")
        _local_model = SentenceTransformer(name)
    return _local_model.encode(texts, normalize_embeddings=True).tolist()


def embed_texts(texts: list[str]) -> tuple[list[list[float]], str]:
    """Returns (normalised vectors, model name). Never mixes models within one call."""
    client = embedder()
    if client is not None:
        try:
            vecs = client.embed(texts)
            return normalise(vecs).tolist(), client.model
        except LLMError as exc:
            log.warning("gemini embeddings failed (%s); using local model", exc)
    return _local(texts), "local"


def normalise(vecs) -> np.ndarray:
    arr = np.asarray(vecs, dtype=np.float32)
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms[norms == 0] = 1
    return arr / norms

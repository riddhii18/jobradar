"""Text embeddings with a small local model (bge-small-en-v1.5, 384 numbers per text).

The model (~130 MB) downloads on first use and is loaded once per worker process.
Vectors are normalised, so cosine similarity is a plain dot product.
"""

from functools import lru_cache
from typing import Any

from app.config import get_settings


@lru_cache
def _model() -> Any:
    from sentence_transformers import SentenceTransformer  # heavy import (torch), so lazy

    return SentenceTransformer(get_settings().embedding_model, device="cpu")


def embed(text: str) -> list[float]:
    vector = _model().encode(text, normalize_embeddings=True)
    return [float(x) for x in vector]


def embed_many(texts: list[str], batch_size: int = 32) -> list[list[float]]:
    """Embed several texts in one model call (much faster than one at a time)."""
    vectors = _model().encode(texts, batch_size=batch_size, normalize_embeddings=True)
    return [[float(x) for x in v] for v in vectors]

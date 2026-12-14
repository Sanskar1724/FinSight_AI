"""Text embeddings for semantic search, chosen to fit a 512 MB free host.

Three backends, tried in this order:

1. ``hosted``: any OpenAI-compatible ``/embeddings`` endpoint. The default is
   Google's free Gemini API with ``gemini-embedding-001`` truncated to 768
   dimensions, so the model runs on Google's servers and costs no RAM here.
2. ``local``: ``fastembed`` with ``BAAI/bge-small-en-v1.5`` (ONNX, about 130 MB).
   It is optional and not in requirements.txt, because it is too heavy for the
   Render free tier. Install it on your own machine for a fully private mode.
3. ``none``: no dense model. Retrieval then uses BM25 only, which our Part 1
   benchmark (FiQA) found far better than the old hashed word vectors.

Vectors are cached in the ``embedding_cache`` table by model and text hash, so
each distinct text is embedded once.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from typing import Sequence

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import EmbeddingCache

logger = logging.getLogger(__name__)

HOSTED_BATCH_SIZE = 64

# Cleared during a private-mode request, so no text leaves the server for
# embedding either.
_hosted_allowed: ContextVar[bool] = ContextVar("hosted_embeddings_allowed", default=True)


@contextmanager
def hosted_embeddings_allowed(allowed: bool):
    token = _hosted_allowed.set(allowed)
    try:
        yield
    finally:
        _hosted_allowed.reset(token)


def _hosted_key() -> str:
    return (settings.embedding_api_key or "").strip()


def embedding_backend() -> str:
    choice = (settings.embedding_provider or "auto").lower()
    if choice == "none":
        return "none"
    if choice in {"auto", "hosted"} and _hosted_key() and _hosted_allowed.get():
        return "hosted"
    if choice in {"auto", "local"} and _local_model() is not None:
        return "local"
    return "none"


def embedding_model_name() -> str | None:
    backend = embedding_backend()
    if backend == "hosted":
        return f"hosted:{settings.embedding_model}:{settings.embedding_dimensions}"
    if backend == "local":
        return f"local:{settings.local_embedding_model}"
    return None


@lru_cache(maxsize=1)
def _local_model():  # pragma: no cover - optional dependency
    try:
        from fastembed import TextEmbedding  # type: ignore[import-not-found]
    except ImportError:
        return None
    try:
        return TextEmbedding(model_name=settings.local_embedding_model)
    except Exception:  # model download failures must not break the app
        logger.warning("Local embedding model could not be loaded", exc_info=True)
        return None


def _normalise(vector: Sequence[float]) -> list[float]:
    norm = math.sqrt(sum(value * value for value in vector))
    if not norm:
        return [0.0 for _ in vector]
    return [round(value / norm, 6) for value in vector]


def _hosted_embed(texts: list[str]) -> list[list[float]]:
    endpoint = settings.embedding_base_url.rstrip("/") + "/embeddings"
    headers = {"Authorization": f"Bearer {_hosted_key()}", "Content-Type": "application/json"}
    vectors: list[list[float]] = []
    with httpx.Client(timeout=settings.ai_timeout_seconds) as client:
        for start in range(0, len(texts), HOSTED_BATCH_SIZE):
            batch = texts[start : start + HOSTED_BATCH_SIZE]
            payload: dict = {"model": settings.embedding_model, "input": batch}
            if settings.embedding_dimensions:
                payload["dimensions"] = settings.embedding_dimensions
            response = client.post(endpoint, headers=headers, json=payload)
            response.raise_for_status()
            data = sorted(response.json()["data"], key=lambda item: item["index"])
            vectors.extend(item["embedding"] for item in data)
    return vectors


def _local_embed(texts: list[str]) -> list[list[float]]:  # pragma: no cover - optional
    model = _local_model()
    return [list(map(float, vector)) for vector in model.embed(texts)]


def _text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def embed_texts(db: Session, texts: Sequence[str]) -> list[list[float]] | None:
    """Embed texts with the active backend, using and filling the cache.

    Returns ``None`` when no dense model is available or the provider fails,
    so callers fall back to lexical search instead of breaking.
    """
    model = embedding_model_name()
    if model is None or not texts:
        return None
    hashes = [_text_hash(text) for text in texts]
    cached = {
        row.text_hash: row.vector_json
        for row in db.scalars(
            select(EmbeddingCache).where(
                EmbeddingCache.model == model, EmbeddingCache.text_hash.in_(set(hashes))
            )
        ).all()
    }
    missing: dict[str, str] = {}
    for text, digest in zip(texts, hashes):
        if digest not in cached and digest not in missing:
            missing[digest] = text
    if missing:
        try:
            raw = (
                _hosted_embed(list(missing.values()))
                if model.startswith("hosted:")
                else _local_embed(list(missing.values()))
            )
        except Exception as exc:  # provider failures must not break search
            logger.warning("Embedding provider failed: %s", type(exc).__name__)
            return None
        rows = []
        for digest, vector in zip(missing.keys(), raw):
            encoded = json.dumps(_normalise(vector))
            cached[digest] = encoded
            rows.append(EmbeddingCache(model=model, text_hash=digest, vector_json=encoded))
        try:
            # A savepoint, so a clash with a concurrent writer only drops the
            # cache rows and never the caller's own pending changes.
            with db.begin_nested():
                db.add_all(rows)
        except Exception:
            logger.info("Embedding cache rows were already written by another request")
    return [json.loads(cached[digest]) for digest in hashes]


def dot(left: Sequence[float], right: Sequence[float]) -> float:
    if len(left) != len(right):
        return 0.0
    return float(sum(a * b for a, b in zip(left, right)))

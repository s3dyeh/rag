"""OpenAI embeddings shared by document indexing and query retrieval."""

from contextlib import nullcontext
from dataclasses import dataclass, field

import numpy as np
from lightrag.utils import EmbeddingFunc

from . import provider

MODEL = "text-embedding-3-small"
DIMENSIONS = 1536
BATCH = 32
UPLOAD_BATCH = BATCH * 3
BYTE_LIMIT = 8192


@dataclass
class IndexProgress:
    """One upload, across its distinct books. Usage excludes later queries."""

    total: int
    stored: int = 0
    existing: int = 0
    inputs: int = 0
    tokens: int | None = 0
    phase: str = "checking"
    source: str = ""
    error: str = ""
    # Only the current write batch. Never serialize the input texts or vectors.
    cache: dict = field(default_factory=dict, repr=False)

    def report(self):
        return {
            "phase": self.phase,
            "model": MODEL,
            "source": self.source,
            "percent": 100
            if self.phase == "ready"
            else min(99, 100 * self.stored // max(self.total, 1)),
            "total": self.total,
            "stored": self.stored,
            "existing": self.existing,
            "written": self.stored - self.existing,
            "inputs": self.inputs,
            "tokens": self.tokens,
            "error": self.error,
        }

    def record(self, response, size):
        self.inputs += size
        usage = getattr(response, "usage", None)
        used = getattr(usage, "total_tokens", None)
        if self.tokens is not None:
            self.tokens = self.tokens + used if isinstance(used, int) else None


class EmbeddingError(RuntimeError):
    def __init__(self, status):
        self.status = status
        super().__init__(
            f"OpenAI embeddings failed ({status}). Check the key, network and quota."
        )


def embedding_text(text: str) -> str:
    """Exclude the internal PDF reference from both embedding backends."""
    return text.partition("\n[PDF ")[0].strip()


def openai_embeddings(*, progress: IndexProgress | None = None, client=None) -> EmbeddingFunc:
    from openai import OpenAIError

    key = provider.api_key()

    async def embed(texts):
        inputs = [embedding_text(s) for s in texts]
        if any(not s or len(s.encode("utf-8")) > BYTE_LIMIT for s in inputs):
            raise ValueError(f"Provide nonempty text of at most {BYTE_LIMIT} UTF-8 bytes.")
        # Only the uploader supplies cached document vectors. Query embeddings
        # remain independent of document progress and of previous searches.
        cached = progress.cache if progress else {}
        pending = list(dict.fromkeys(t for t in inputs if t not in cached))
        vectors = dict(cached)
        try:
            async with nullcontext(client) if client else provider.client(key) as sdk:
                size = UPLOAD_BATCH if progress else BATCH
                for i in range(0, len(pending), size):
                    batch = pending[i : i + size]
                    response = await sdk.embeddings.create(
                        model=MODEL, input=batch, encoding_format="float"
                    )
                    if progress:
                        progress.record(response, len(batch))
                    rows = sorted(response.data, key=lambda r: r.index)
                    if response.model != MODEL or [r.index for r in rows] != list(
                        range(len(batch))
                    ):
                        raise ValueError("Incomplete embedding response")
                    vectors.update(
                        (text, r.embedding) for text, r in zip(batch, rows, strict=True)
                    )
        except OpenAIError as exc:
            status = getattr(exc, "status_code", None) or "connection"
            raise EmbeddingError(status) from None
        matrix = np.asarray([vectors[t] for t in inputs], dtype=np.float32)
        if (
            matrix.shape != (len(inputs), DIMENSIONS)
            or not np.isfinite(matrix).all()
            or not matrix.any(axis=1).all()
        ):
            raise ValueError("Invalid embedding vectors")
        return matrix

    return EmbeddingFunc(
        embedding_dim=DIMENSIONS,
        max_token_size=BYTE_LIMIT,
        model_name=MODEL,
        func=embed,
    )

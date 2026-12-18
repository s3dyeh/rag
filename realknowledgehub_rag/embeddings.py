"""Optional OpenAI embeddings for the statistical profile only."""

import numpy as np
from lightrag.utils import EmbeddingFunc

from . import provider

MODEL = "text-embedding-3-small"
DIMENSIONS = 1536
BATCH = 32
BYTE_LIMIT = 8192


def embedding_text(text: str) -> str:
    """Exclude the internal PDF reference from both embedding backends."""
    return text.partition("\n[PDF ")[0].strip()


def openai_embeddings() -> EmbeddingFunc:
    from openai import OpenAIError

    key = provider.api_key()

    async def embed(texts):
        inputs = [embedding_text(s) for s in texts]
        if any(not s or len(s.encode("utf-8")) > BYTE_LIMIT for s in inputs):
            raise ValueError(
                f"Provide nonempty text of at most {BYTE_LIMIT} UTF-8 bytes."
            )
        vectors = []
        try:
            async with provider.client(key) as client:
                for i in range(0, len(inputs), BATCH):
                    batch = inputs[i : i + BATCH]
                    response = await client.embeddings.create(
                        model=MODEL, input=batch, encoding_format="float"
                    )
                    rows = sorted(response.data, key=lambda r: r.index)
                    if [r.index for r in rows] != list(range(len(batch))):
                        raise ValueError("Incomplete embedding response")
                    vectors.extend(r.embedding for r in rows)
        except OpenAIError as exc:
            status = getattr(exc, "status_code", None) or "connection"
            raise RuntimeError(
                f"OpenAI embeddings failed ({status}). Check the key, network and quota."
            ) from None
        matrix = np.asarray(vectors, dtype=np.float32)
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

"""Vector-only insertion of pre-segmented PDF evidence into native LightRAG stores."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from hashlib import sha256
from typing import TYPE_CHECKING

from lightrag import LightRAG
from lightrag.base import DocStatus
from lightrag.kg.shared_storage import get_namespace_lock
from lightrag.utils import compute_mdhash_id

from .embeddings import BATCH, BYTE_LIMIT, UPLOAD_BATCH, IndexProgress, embedding_text

if TYPE_CHECKING:
    from .books import StatisticalBook


def chunks_for(book: StatisticalBook) -> dict[str, dict]:
    """Keep the LightRAG IDs and byte tokenizer used by existing statistical indexes."""
    chunks = {}
    for order, item in enumerate(book.content_list):
        text = item["text"]
        size = len(text.encode("utf-8"))
        if size > BYTE_LIMIT:
            raise ValueError(
                "An observation exceeds the index budget. Inspect the source before indexing."
            )
        uid = compute_mdhash_id(text, prefix="chunk-")
        if uid in chunks:
            raise ValueError("Duplicate observation reference in PDF evidence")
        chunks[uid] = {
            "content": text,
            "full_doc_id": book.doc_id,
            "file_path": book.source,
            "chunk_order_index": order,
            "tokens": size,
            "page_idx": item["page_idx"],
            "source_id": item["metadata"]["source_id"],
            **(
                {
                    "text_recovery": item["metadata"]["text_recovery"],
                    "citation": item["metadata"]["citation"],
                }
                if item["metadata"].get("text_recovery")
                else {}
            ),
            **(
                {
                    "source_recovery": item["metadata"]["source_recovery"],
                    "citation": item["metadata"]["citation"],
                }
                if item["metadata"].get("source_recovery")
                else {}
            ),
        }
    return chunks


async def _missing_vectors(rag, chunks):
    if rag.vector_storage == "PGVectorStorage":
        store = rag.chunks_vdb
        # Only fetch IDs; native get_by_ids reads every float and can return
        # an empty result on a DB error, which could trigger paid re-embedding.
        found = await store.db.query(
            f"SELECT id FROM {store.table_name} WHERE workspace=$1 AND full_doc_id=$2 "
            "AND content_vector IS NOT NULL AND id=ANY($3::text[])",
            [store.workspace, next(iter(chunks.values()))["full_doc_id"], list(chunks)],
            multirows=True,
        )
        present = {row["id"] for row in found}
        return {uid: item for uid, item in chunks.items() if uid not in present}
    # Bound memory when a file-backed store returns the full vector payload.
    missing = {}
    keys = list(chunks)
    for start in range(0, len(keys), 512):
        ids = keys[start : start + 512]
        vectors = await rag.chunks_vdb.get_by_ids(ids)
        if not vectors:
            vectors = [None] * len(ids)
        for uid, vector in zip(ids, vectors, strict=True):
            if not vector or vector.get("full_doc_id") != chunks[uid]["full_doc_id"]:
                missing[uid] = chunks[uid]
    return missing


def _batches(missing):
    batch, size = {}, 0
    for uid, chunk in missing.items():
        if len(batch) == UPLOAD_BATCH or size + chunk["tokens"] > BATCH * BYTE_LIMIT:
            yield batch
            batch, size = {}, 0
        batch[uid] = chunk
        size += chunk["tokens"]
    if batch:
        yield batch


# Same reference separator as embedding_text(). The model-specific pgvector table
# is the cache. A hash accelerates lookup; full text equality decides reuse.
_INPUT = "split_part(content, chr(10) || '[PDF ', 1)"


async def _reuse(store, batch):
    inputs = list({embedding_text(row["content"]) for row in batch.values()})
    rows = await store.db.query(
        f"""SELECT src.body, hit.content_vector::real[] AS content_vector
            FROM unnest($1::text[]) AS src(body)
            CROSS JOIN LATERAL (
                SELECT content_vector FROM {store.table_name}
                WHERE md5({_INPUT}) = md5(src.body) AND {_INPUT} = src.body
                AND content_vector IS NOT NULL LIMIT 1
            ) AS hit""",
        [inputs],
        multirows=True,
    )
    return {row["body"]: row["content_vector"] for row in rows}


async def _write_vectors(rag, missing, progress):
    store = rag.chunks_vdb
    if progress:
        progress.phase = "embedding"
        if rag.vector_storage == "PGVectorStorage":
            await store.db.query(
                f"CREATE INDEX IF NOT EXISTS rkh_openai_3small_1536_input "
                f"ON {store.table_name} (md5({_INPUT}))"
            )
    for batch in _batches(missing) if progress else (missing,):
        if progress and rag.vector_storage == "PGVectorStorage":
            progress.cache = await _reuse(store, batch)
        try:
            await store.upsert(batch)
            if await store.index_done_callback() is False or await _missing_vectors(rag, batch):
                raise RuntimeError("LightRAG did not persist all observation vectors")
            if progress:
                progress.stored += len(batch)
        finally:
            if progress:
                progress.cache.clear()


async def insert_book(
    rag: LightRAG, book: StatisticalBook, *, progress: IndexProgress | None = None
) -> str:
    """Write a completion record only after all document stores have persisted.

    LightRAG's custom-chunk path extracts entities again and loses page_idx.
    Its public storage APIs accept already validated, page-aware records directly.
    """
    chunks = chunks_for(book)
    doc_id = book.doc_id
    audit = (
        {"text_reviews": book.text_reviews, "text_merge": book.text_merge}
        if book.text_reviews
        else {}
    )
    if book.visual_evidence_audit:
        audit["visual_evidence_audit"] = book.visual_evidence_audit
    audit_revision = (
        sha256(json.dumps(audit, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        if audit
        else None
    )
    await rag.initialize_storages()
    async with get_namespace_lock("statistical_index", workspace=rag.workspace):
        previous = await rag.doc_status.get_by_id(doc_id) or {}
        missing = await _missing_vectors(rag, chunks)
        if progress:
            count = len(chunks) - len(missing)
            progress.existing += count
            progress.stored += count
        missing_text = await rag.text_chunks.filter_keys(set(chunks))
        missing_doc = await rag.full_docs.filter_keys({doc_id})
        previous_metadata = previous.get("metadata", {}) or {}
        audit_changed = (
            audit_revision is not None
            and previous_metadata.get("text_review_revision") != audit_revision
        )
        if not (missing or missing_text or missing_doc or audit_changed) and (
            previous.get("status") == DocStatus.PROCESSED
            and previous.get("chunks_list") == list(chunks)
        ):
            return doc_id

        if missing:
            await _write_vectors(rag, missing, progress)
        if progress:
            progress.phase = "saving"
        if missing_text:
            await rag.text_chunks.upsert({k: v for k, v in chunks.items() if k in missing_text})
            await rag.text_chunks.index_done_callback()
        content = "\n\n".join(item["content"] for item in chunks.values())
        if missing_doc or audit_changed:
            await rag.full_docs.upsert(
                {doc_id: {"content": content, "file_path": book.source, **audit}}
            )
            await rag.full_docs.index_done_callback()
        now = datetime.now(timezone.utc).isoformat()
        await rag.doc_status.upsert(
            {
                doc_id: {
                    "status": DocStatus.PROCESSED,
                    "content_summary": content[:100],
                    "content_length": len(content),
                    "file_path": book.source,
                    "chunks_list": list(chunks),
                    "chunks_count": len(chunks),
                    "created_at": previous.get("created_at", now),
                    "updated_at": now,
                    "metadata": {
                        **previous_metadata,
                        "vector_only": True,
                        **({"text_review_revision": audit_revision} if audit_revision else {}),
                    },
                }
            }
        )
        return doc_id

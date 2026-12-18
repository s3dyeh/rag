"""Vector-only insertion of pre-segmented PDF evidence into native LightRAG stores."""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
from typing import TYPE_CHECKING

from lightrag import LightRAG
from lightrag.base import DocStatus
from lightrag.kg.shared_storage import get_namespace_lock
from lightrag.utils import compute_mdhash_id

from .embeddings import BYTE_LIMIT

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
            **({"text_recovery": item["metadata"]["text_recovery"], "citation": item["metadata"]["citation"]}
               if item["metadata"].get("text_recovery") else {}),
            **({"source_recovery": item["metadata"]["source_recovery"], "citation": item["metadata"]["citation"]}
               if item["metadata"].get("source_recovery") else {}),
        }
    return chunks


async def _missing_vectors(rag, chunks):
    # PGVectorStorage returns [] on a completely empty batch and fetches full
    # vectors for existing IDs. Bound peak memory and preserve partial retries.
    missing = {}
    keys = list(chunks)
    for start in range(0, len(keys), 512):
        ids = keys[start:start+512]
        vectors = await rag.chunks_vdb.get_by_ids(ids)
        if not vectors:
            vectors = [None] * len(ids)
        for uid, vector in zip(ids, vectors, strict=True):
            if not vector or vector.get("full_doc_id") != chunks[uid]["full_doc_id"]:
                missing[uid] = chunks[uid]
    return missing


async def insert_book(rag: LightRAG, book: StatisticalBook) -> str:
    """Write a completion record only after all document stores have persisted.

    LightRAG's custom-chunk path extracts entities again and loses page_idx.
    Its public storage APIs accept already validated, page-aware records directly.
    """
    chunks = chunks_for(book)
    doc_id = book.doc_id
    audit = {"text_reviews": book.text_reviews, "text_merge": book.text_merge} if book.text_reviews else {}
    if book.visual_evidence_audit:
        audit["visual_evidence_audit"] = book.visual_evidence_audit
    audit_revision = sha256(json.dumps(audit, ensure_ascii=False, sort_keys=True).encode()).hexdigest() if audit else None
    await rag.initialize_storages()
    async with get_namespace_lock("statistical_index", workspace=rag.workspace):
        previous = await rag.doc_status.get_by_id(doc_id) or {}
        missing = await _missing_vectors(rag, chunks)
        missing_text = await rag.text_chunks.filter_keys(set(chunks))
        missing_doc = await rag.full_docs.filter_keys({doc_id})
        previous_metadata = previous.get("metadata", {}) or {}
        audit_changed = audit_revision is not None and previous_metadata.get("text_review_revision") != audit_revision
        if not (missing or missing_text or missing_doc or audit_changed) and (
            previous.get("status") == DocStatus.PROCESSED
            and previous.get("chunks_list") == list(chunks)
        ):
            return doc_id

        if missing:
            await rag.chunks_vdb.upsert(missing)
            if (
                await rag.chunks_vdb.index_done_callback() is False
                or await _missing_vectors(rag, missing)
            ):
                raise RuntimeError("LightRAG did not persist all observation vectors")
        if missing_text:
            await rag.text_chunks.upsert(
                {k: v for k, v in chunks.items() if k in missing_text}
            )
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
                    "metadata": {**previous_metadata, "vector_only": True,
                                 **({"text_review_revision": audit_revision} if audit_revision else {})},
                }
            }
        )
        return doc_id

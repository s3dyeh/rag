"""Run inside the app container before allowing Nginx to reach it."""

import asyncio
import json
import os
import urllib.request
from pathlib import Path

from realsoft_pdf import Block, Page, ParseResult

from realknowledgehub_rag.books import StatisticalBook
from realknowledgehub_rag.retrieval import _indexed


async def main():
    root = "http://127.0.0.1:8000/"
    with urllib.request.urlopen(root + "api/health", timeout=8) as r:
        assert json.load(r)["storage"] == "pgvector"
    with urllib.request.urlopen(root, timeout=8) as r:
        assert b'id="root"' in r.read()
    text = "Annual energy generation indicators"
    doc = ParseResult([Page(0, "", "extracted", [Block(1, "check", None, text)])])
    b = StatisticalBook.from_evidence(doc.pre_ingest().retrieval_dict(), "probe.json")
    async with _indexed(b, Path(os.environ["RKH_INDEX"]), "local") as rag:
        assert type(rag.chunks_vdb).__name__ == "PGVectorStorage"
        rows = await rag.chunks_vdb.query(text, top_k=1)
        assert rows and rows[0]["content"] == b.content_list[0]["text"]
    print("PASS - React / API / pgvector write and search")


asyncio.run(main())

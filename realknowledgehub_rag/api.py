"""Single-worker statistical chat. Serve the React build from the same origin."""

import asyncio
import logging
import os
import secrets
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from time import monotonic
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Request, Response, UploadFile
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .answers import cell_label, result_cells
from .books import StatisticalBook
from .conversation import Conversation
from .embeddings import MODEL, EmbeddingError, IndexProgress
from .exports import INVALID, MAX_BYTES, parse_export
from .provider import setting
from .retrieval import index_upload, retrieve, review_links, valid_question
from .reviews import LinkReviews, conflicting_years, review_cells

WEB = Path(__file__).resolve().parents[1] / "web" / "dist"
EXPIRED = "انتهت الجلسة. أضف مصادر البيانات من جديد."


@dataclass
class Library:
    books: list[StatisticalBook]
    progress: IndexProgress | None = None
    chats: dict[str, Conversation] = field(default_factory=dict)
    touched: float = field(default_factory=monotonic)


class Options(BaseModel):
    graph: bool = True
    semantic: bool | None = None
    llm: bool = False
    semantic_links: bool = False


class Question(Options):
    question: str = Field(min_length=1, max_length=4096)
    thread: str = Field(pattern=r"^[a-zA-Z0-9-]{1,64}$")


class Decision(BaseModel):
    status: Literal["pending", "approved", "rejected"]
    version: int = Field(ge=0)


def decode(name, raw):
    try:
        return StatisticalBook.from_evidence(parse_export(raw), name)
    except Exception as exc:
        raise HTTPException(422, INVALID) from exc


def evidence(cell, book):
    return dict(
        label=cell_label(cell),
        value=cell.get("value"),
        year=cell.get("year"),
        unit=cell.get("unit"),
        page=cell.get("source_page"),
        table=cell.get("table_ref") or cell.get("table_id"),
        file=cell.get("book", book.reference)["file"],
    )


def create_app(folder=None):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    directory = Path(folder or os.getenv("RKH_INDEX", ".storage")).resolve()
    sessions = OrderedDict()
    gate = asyncio.Lock()
    pg = os.getenv("RKH_VECTOR_STORAGE") == "PGVectorStorage"
    tasks = set()

    async def run_index(session):
        progress = session.progress
        async with gate:
            try:
                await index_upload(session.books, directory, progress)
            except Exception as exc:
                # Never expose a key, document fragment or upstream response.
                reason = exc.status if isinstance(exc, EmbeddingError) else type(exc).__name__
                logging.getLogger(__name__).error(
                    "Indexing failed (%s) during %s", reason, progress.phase
                )
                progress.error = {
                    401: "رفض OpenAI المفتاح. راجع إعدادات الخادم.",
                    429: "بلغت حدّ الطلبات أو الرصيد لدى OpenAI.",
                    "connection": "تعذّر الاتصال بخدمة OpenAI.",
                }.get(reason, "تعذّر إكمال الفهرسة. أعد المحاولة لاستكمال الدفعات المحفوظة.")
                progress.phase = "failed"
            finally:
                session.touched = monotonic()

    @app.middleware("http")
    async def protect(request: Request, call_next):
        from fastapi.responses import JSONResponse

        if request.method not in ("GET", "HEAD"):
            if request.headers.get("x-rag-client") != "web":
                return JSONResponse({"detail": "طلب مرفوض"}, 403)
            length = request.headers.get("content-length", "")
            if not length.isdecimal() or int(length) > MAX_BYTES + 65536:
                return JSONResponse({"detail": INVALID}, 413)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Cache-Control"] = "private, no-store"
        return response

    async def single():
        async with gate:
            for token, session in list(sessions.items()):
                if monotonic() - session.touched > 3600:
                    del sessions[token]
            yield

    def key(request):
        return request.headers.get("x-library", "")

    def lookup(request):
        token = key(request)
        if token not in sessions or monotonic() - sessions[token].touched > 3600:
            raise HTTPException(410, EXPIRED)
        sessions.move_to_end(token)
        sessions[token].touched = monotonic()
        return sessions[token]

    Exclusive = Annotated[None, Depends(single)]

    async def library(request: Request, _: Exclusive):
        session = lookup(request)
        if session.progress and session.progress.phase != "ready":
            raise HTTPException(409, session.progress.error or "الفهرسة قيد التنفيذ.")
        return session

    Selection = Annotated[Library, Depends(library)]

    @app.get("/api/index")
    async def status(request: Request):
        # Keep polling independent of the single writer's lock.
        progress = lookup(request).progress
        return progress.report() if progress else {"phase": "ready", "percent": 100}

    @app.get("/api/health")
    async def health():
        return {
            "ok": True,
            "storage": "pgvector" if pg else "local",
            "openai": bool(setting("OPENAI_API_KEY")),
            "auto_index": MODEL if pg else None,
        }

    @app.post("/api/books")
    async def upload(
        request: Request, response: Response, files: list[UploadFile], _: Exclusive
    ):
        # Replacing a selection invalidates its old context, even on validation failure.
        sessions.pop(key(request), None)
        if not 1 <= len(files) <= 12 or sum(f.size or 0 for f in files) > MAX_BYTES:
            raise HTTPException(422, INVALID)
        documents = {}
        for position, file in enumerate(files):
            name = Path((file.filename or "").replace(chr(92), "/")).name
            if Path(name).suffix.lower() != ".json":
                raise HTTPException(422, INVALID)
            document = await asyncio.to_thread(decode, name, await file.read())
            documents.setdefault(document.doc_id, (position, document))
        books = [book for _, book in documents.values()]
        if pg and not setting("OPENAI_API_KEY"):
            raise HTTPException(503, "فهرسة OpenAI تحتاج مفتاحًا على الخادم.")
        token = secrets.token_urlsafe(32)
        while len(sessions) >= 3:
            sessions.popitem(last=False)
        session = sessions[token] = Library(books)
        if pg:
            session.progress = IndexProgress(sum(len(b.content_list) for b in books))
            task = asyncio.create_task(run_index(session))
            tasks.add(task)
            task.add_done_callback(tasks.discard)
            response.status_code = 202
        return {
            "token": token,
            "index": session.progress.report() if session.progress else None,
            "books": [
                {
                    "id": b.doc_id,
                    "file_index": documents[b.doc_id][0],
                    "name": b.source,
                    "records": len(b.content_list),
                    "pages": b._index.document["total_pages"],
                    "usage": b.usage,
                }
                for b in books
            ],
        }

    @app.delete("/api/books")
    async def close(request: Request, _: Exclusive):
        sessions.pop(key(request), None)
        return {"ok": True}

    @app.post("/api/ask")
    async def ask(body: Question, current: Selection):
        if not valid_question(body.question):
            raise HTTPException(422, "اكتب سؤالًا قصيرًا.")
        if body.thread not in current.chats and len(current.chats) >= 50:
            current.chats.pop(next(iter(current.chats)))
        previous = current.chats.get(body.thread)
        conversation = Conversation(previous.focus if previous else None)
        semantic = pg if body.semantic is None else body.semantic
        hits = await retrieve(
            current.books,
            directory,
            body.question.strip(),
            conversation=conversation,
            embedding="openai" if semantic else "local",
            llm=body.llm,
            graph=body.graph,
            semantic_links=body.semantic_links and body.graph,
        )
        selected = next(b for b in current.books if b.doc_id == hits["doc_id"])
        current.chats[body.thread] = conversation
        return {
            "answer": hits["answer"],
            "status": hits.get("answer_status"),
            "sources": hits.get("sources", []),
            "rows": [evidence(c, selected) for c in result_cells(selected, hits)],
            "details": {
                k: v for k, v in hits.items() if k not in ("file_usage", "answer", "sources")
            },
        }

    @app.post("/api/links")
    async def links(options: Options, current: Selection):
        saved = await review_links(current.books, directory, discover=options.semantic_links)
        books = {b.doc_id: b for b in current.books}
        results = []
        for link in saved.values():
            cells = review_cells(books, link["members"])
            results.append(
                {
                    **{k: link[k] for k in ("id", "version", "status", "similarity")},
                    "conflicts": conflicting_years(cells),
                    "rows": [evidence(c, current.books[0]) for c in cells],
                }
            )
        return results

    @app.put("/api/links/{uid}")
    async def decide(uid: str, body: Decision, current: Selection):
        try:
            LinkReviews(directory, current.books).decide(uid, body.status, body.version)
        except ValueError as exc:
            raise HTTPException(409, "تغيّر الرابط. حدّث القائمة.") from exc
        return {"ok": True}

    if WEB.is_dir():
        app.mount("/", StaticFiles(directory=WEB, html=True))
    return app

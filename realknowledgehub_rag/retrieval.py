"""البحث في الكتب الإحصائية بالعربية واللهجة الخليجية والإنجليزية."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
from contextlib import AsyncExitStack, asynccontextmanager, nullcontext
from dataclasses import replace
from hashlib import blake2s
from pathlib import Path

import numpy as np
from lightrag import LightRAG
from lightrag.kg.networkx_impl import NetworkXStorage
from lightrag.kg.shared_storage import initialize_share_data
from lightrag.namespace import NameSpace
from lightrag.utils import EmbeddingFunc, Tokenizer
from realsoft_pdf import normalize_for_search
from realsoft_pdf.resources import YEAR_PATTERN

from . import provider
from .answers import compose, result_cells
from .books import StatisticalBook
from .conversation import Conversation
from .embeddings import (
    BATCH,
    BYTE_LIMIT,
    MODEL,
    UPLOAD_BATCH,
    IndexProgress,
    embedding_text,
    openai_embeddings,
)
from .graph import BookGraph
from .language import search_terms as _terms
from .query import Question, calculate, interpret, resolve_direct
from .reviews import LinkReviews
from .relations import related_field
from .trade import question_scope, trade_answer

DIM = 512
DEFAULT_INDEX = Path("rag_storage_statistics")


_SOURCE_WORDS = {"شكل", "الشكل", "رسم", "الرسم", "البياني", "جدول", "الجدول", "النص", "نص", "chart", "table", "figure",
                 "مطبوع", "المطبوع", "رقم", "قيمة", "القيمة", "كم", "ما", "هي", "هو", "حسب", "عن"}
_ARABIC_LOOKUP = str.maketrans("أإآىة", "ااايه")


def _source_terms(text: str) -> set[str]:
    """Match printed labels while tolerating common Arabic inflection and spelling."""
    terms = set()
    for word in _terms(text.translate(_ARABIC_LOOKUP)):
        if word.isnumeric() or word in _SOURCE_WORDS:
            continue
        word = re.sub(r"^(?:[ولبفك]?ال|لل)(?=[ء-ي]{3})", "", word)
        if word.endswith("ات") and len(word) > 4:
            word = word[:-2] + "ه"
        terms.add(word)
    return terms


def _verified_source_lookup(book: StatisticalBook, question: Question) -> dict | None:
    """Bind a published value to a unique reviewed row, or return a cited text extract.

    A request for a printed percentage or an annual average is a lookup when
    the source contains that indicator and period explicitly. Arithmetic and
    comparisons continue through the normal statistical planner.
    """
    query = question.normalized
    if question.series_request:
        return None
    if not question.years and not question.operation and not question.steps:
        if field := related_field(book.statistical_tables, question):
            return {
                "source_lookup": "text",
                "matching_cells": 0,
                "facts": [],
                "passages": [field],
                "suggestions": [],
                "analysis": None,
                "embedding": None,
            }
    chart = bool(re.search(r"\b(?:شكل|الشكل|رسم|الرسم|chart|figure)\b", query))
    text_only = bool(re.search(r"\b(?:النص|نص|text)\b", query))
    table_only = bool(re.search(r"\b(?:جدول|الجدول|table)\b", query))
    if question.periods or question.steps or question.comparison or (question.pair or len(question.operands) > 1) and not (chart or text_only or table_only):
        return None
    if re.search(r"\b(?:احسب|قارن|مقارنة|فرق|الفرق|زائد|ناقص|تقسيم|معدل النمو|جمع|متوسط السنوات|ترتيب|أعلى|أقل|اكبر|اعلى|اقل)\b", question.effective + " " + query):
        return None
    years = _years(_terms(query))
    if len(years) > 1:
        return None
    percent = bool(re.search(r"\b(?:نسبة|النسبة|نسبه|النسبه|percent|percentage)\b|%", query))
    terms = _source_terms(query)
    if not terms:
        return None

    ranked = []
    if not text_only:
        for item in book.content_list:
            m = item["metadata"]
            recovery = m.get("source_recovery")
            if not recovery or m.get("kind") != "fact" or not question.accepts(m):
                continue
            task = recovery.get("task")
            if chart and task != "chart" or table_only and task != "table":
                continue
            if years and str(m.get("year")) not in years:
                continue
            if percent and m.get("unit_kind") != "percent":
                continue
            subject = _source_terms(m.get("subject_ar", "") + " " + m.get("subject_en", ""))
            if not terms & subject:
                continue
            measure = _source_terms(m.get("measure", ""))
            words = _source_terms(embedding_text(item["text"]))
            if m.get("unit_kind") == "percent":
                words.add("نسبه")
            matched = terms & words
            complete_indicator = task == "card" and terms <= subject
            if len(matched) < max(2, (len(terms) * 2 + 2) // 3) or not (matched - subject or complete_indicator):
                continue
            score = 3 * len(matched) + 2 * len(terms & subject) + 2 * len(terms & measure)
            if not percent and m.get("unit_kind") == "percent":
                score -= 2
            ranked.append((score, item))
        ranked.sort(key=lambda pair: pair[0], reverse=True)
        if ranked and (len(ranked) == 1 or ranked[0][0] - ranked[1][0] >= 2):
            item = ranked[0][1]
            return {"source_lookup": "fact", "matching_cells": 1, "facts": [dict(item["metadata"], text=item["text"])],
                    "passages": [], "suggestions": [], "analysis": None, "embedding": None}
    if chart or table_only:
        return None
    ranked = []
    for item in book.prose:
        if not item["metadata"].get("text_recovery"):
            continue
        words = _source_terms(embedding_text(item["text"]))
        matched = terms & words
        if len(matched) < max(3, (len(terms) * 2 + 2) // 3):
            continue
        if years and not years <= _years(_terms(item["text"])):
            continue
        ranked.append((len(matched), item))
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    if ranked and (len(ranked) == 1 or ranked[0][0] > ranked[1][0]):
        return {"source_lookup": "text", "matching_cells": 0, "facts": [], "passages": [ranked[0][1]],
                "suggestions": [], "analysis": None, "embedding": None}
    return None


class _Bytes:
    def encode(self, text):
        return list(text.encode("utf-8"))

    def decode(self, tokens):
        return bytes(tokens).decode("utf-8", errors="replace")


async def _no_generation(*args, **kwargs):
    raise RuntimeError(
        "The statistical retrieval profile does not call a language model"
    )


async def _lexical_vectors(texts):
    """Stable, signed feature hashing over normalized words. No semantic model."""
    vectors = np.zeros((len(texts), DIM), dtype=np.float32)
    for row, text in enumerate(texts):
        for word in sorted(_terms(embedding_text(text))):
            digest = blake2s(word.encode(), digest_size=4).digest()
            vectors[row, int.from_bytes(digest[:2], "big") % DIM] += (
                1 if digest[2] & 1 else -1
            )
        if not vectors[row].any():
            vectors[row, 0] = 1
    return vectors


def _workspace(folder: Path, name: str) -> str:
    # LightRAG keys in-memory stores by workspace alone. Keep existing disk paths.
    if folder != Path(__file__).resolve().parents[1] / DEFAULT_INDEX:
        name += "_" + blake2s(str(folder).encode(), digest_size=8).hexdigest()
    return name


@asynccontextmanager
async def _graph_store(graph: BookGraph, folder: Path):
    """Open only the existing LightRAG graph. No parser, vectors or LLM needed."""
    folder = folder.resolve()
    initialize_share_data()
    store = NetworkXStorage(
        namespace=NameSpace.GRAPH_STORE_CHUNK_ENTITY_RELATION,
        workspace=_workspace(folder, graph.workspace),
        global_config={"working_dir": str(folder)},
        embedding_func=None,
    )
    await store.initialize()
    try:
        await graph.bind(store)
        yield store
    finally:
        await store.finalize()


def local_rag(
    folder: Path,
    book: StatisticalBook,
    *,
    embedding: str = "local",
    graph: BookGraph | None = None,
    progress: IndexProgress | None = None,
    client=None,
) -> LightRAG:
    """Isolate revisions so an earlier edition cannot supply a stale numeric answer."""
    if embedding not in ("openai", "local"):
        raise ValueError("Unknown embedding backend")
    semantic = embedding == "openai"
    prefix = "stats_openai_3small_1536_v1_" if semantic else "stats_v1_"
    folder = folder.resolve()
    workspace = _workspace(
        folder, graph.workspace if graph else prefix + book.doc_id[4:28]
    )
    backend = os.getenv("RKH_VECTOR_STORAGE", "NanoVectorDBStorage")
    if backend not in {"PGVectorStorage", "NanoVectorDBStorage"}:
        raise ValueError("Unknown vector store")
    return LightRAG(
        vector_storage=backend,
        working_dir=str(folder),
        addon_params={"language": "Arabic"},
        workspace=workspace,
        llm_model_func=_no_generation,
        embedding_func=openai_embeddings(progress=progress, client=client)
        if semantic
        else EmbeddingFunc(
            embedding_dim=DIM,
            max_token_size=BYTE_LIMIT,
            model_name="local-lexical-v1",
            func=_lexical_vectors,
        ),
        embedding_batch_num=UPLOAD_BATCH if progress else BATCH,
        embedding_func_max_async=2,
        tokenizer=Tokenizer("utf8-bytes", _Bytes()),
        chunk_token_size=BYTE_LIMIT,
        chunk_overlap_token_size=0,
    )


def _subject_coverage(query_terms: set[str], m: dict) -> int:
    """Prefer explicit row subjects over words found only in a wider table caption."""
    names = [_terms(m.get(key, "")) for key in ("subject_ar", "subject_en")]
    return max((len(name) for name in names if name and name <= query_terms), default=0)


def _years(terms):
    return {w for w in terms if re.fullmatch(YEAR_PATTERN, w)}


def _candidate_score(query_terms: set[str], item: dict, similarity: float = 0) -> int:
    """Keep suggestions separate. Never relax an explicit period or amount."""
    m = item["metadata"]
    years = _years(query_terms)
    if years and str(m.get("year")) not in years:
        return 0
    for word in query_terms - years:
        if re.match(r"[+-]?\d", word) and word not in (
            m.get("numeric_value"),
            m.get("normalized_value"),
        ):
            return 0
    subjects = _terms(" ".join(m.get(k, "") for k in ("subject_ar", "subject_en")))
    measure = _terms(m.get("measure", ""))
    # Avoid treating an incidental term in a broad caption as a subject match.
    shared = (query_terms - years) & (subjects | measure)
    if not shared and similarity <= 0:
        return 0
    return (
        1
        + 3 * len(shared)
        + len(subjects & query_terms)
        + 8 * _subject_coverage(query_terms, m)
    )


@asynccontextmanager
async def _indexed(book, folder, embedding, *, progress=None, client=None):
    rag = local_rag(folder, book, embedding=embedding, progress=progress, client=client)
    try:
        await book.insert(rag, progress=progress)
        yield rag
    finally:
        await rag.finalize_storages()


async def index_upload(books, folder, progress: IndexProgress):
    """Use the same indexes as semantic lookup, closing each book before the next."""
    async with provider.client(provider.api_key()) as client:
        for book in books:
            progress.source = book.source
            progress.phase = "checking"
            async with _indexed(book, folder, "openai", progress=progress, client=client):
                pass
    if progress.stored != progress.total:
        raise RuntimeError("Incomplete vector index")
    progress.phase = "graph"
    async with _graph_store(BookGraph(books), folder):
        pass
    progress.phase = "ready"


def valid_question(query: str) -> bool:
    return bool(query.strip()) and len(query.encode()) <= BYTE_LIMIT


async def search(
    rag: LightRAG | Path,
    book: StatisticalBook,
    query: str,
    limit: int = 5,
    *,
    embedding: str = "local",
    llm: bool = False,
    conversation: Conversation | None = None,
) -> dict:
    """Search an existing single-book index with the same graph and answer pipeline."""
    if not valid_question(query):
        raise ValueError("Supply a short nonempty query")
    return await retrieve(
        book, rag, query, limit, embedding=embedding, llm=llm, conversation=conversation
    )


def _overlap(item, terms):
    return len(terms & _terms(embedding_text(item["text"])))


def _context(book, query, terms, limit):
    passages = book.context_passages(query, limit)
    if len(passages) == limit:
        return passages
    # PDF search requires all terms. Keep nearby prose even if the year or
    # numeric value occurs only in the table, without embedding the book.
    seen = {p["metadata"]["source_id"] for p in passages}
    nearby = [
        (score, item)
        for item in book.prose
        if item["metadata"]["source_id"] not in seen
        and (score := _overlap(item, terms))
    ]
    nearby.sort(key=lambda pair: -pair[0])
    return passages + [item for _, item in nearby[: limit - len(passages)]]


def _resolve(book, question, limit, analysis, terms):
    """Resolve a complete calculation or released cells before any similarity search."""
    result = {
        "analysis": analysis,
        "matching_cells": 0,
        "facts": [],
        "passages": [],
        "suggestions": [],
        "embedding": None,
    }
    if question.issue:
        return result
    if analysis and ("rows" in analysis or "evidence" in analysis):
        result["matching_cells"] = len(
            analysis.get("rows") or analysis.get("evidence", ())
        )
        return result
    query = question.lookup(book)
    if query != question.normalized:
        terms = _terms(query)
    # A scoped follow-up already has verified source IDs. Avoid searching
    # unrelated captions or losing a country carried by a column heading.
    candidates = (
        [book.numeric_cells[uid] for uid in question.bindings]
        if question.bindings
        else [
            book.annual_cells[uid]
            for uid in question.series
            if book.annual_cells[uid]["year"] in question.years
        ]
        if question.anchor_book and not question.operation and question.years
        else book.search_facts(query)
    )
    matches = [f for f in candidates if question.accepts(f)]
    if not question.operation and len(matches) != 1:
        matches = book.statistical_tables.narrow(question, matches)
    direct = [f for f in matches if _subject_coverage(terms, f)]
    if direct:
        matches = direct
    result["matching_cells"] = len(matches)
    for fact in matches[:limit]:
        uid = fact["id"]
        item = book.by_id[uid]
        entry = dict(item["metadata"], text=fact["embedding_text"])
        if "unit_en" in fact:
            entry["unit_en"] = fact["unit_en"]
        if question.periods:
            entry["period"] = question.periods[0].label
        elif earlier := book.previous_year(uid):
            entry["previous_year"] = earlier
        result["facts"].append(entry)
    if matches:
        result["passages"] = _context(book, query, terms, limit)
    return result


class _QueryVectors:
    """Embed each wording once per question and share vectors across book workspaces."""

    def __init__(self, question: Question):
        self.question = question
        self.vectors = None

    async def candidates(self, rag, limit):
        k = max(60, limit)
        q = self.question
        if rag.embedding_func.model_name != MODEL:
            return await rag.chunks_vdb.query(q.normalized, top_k=k)
        inputs = [q.effective]
        if q.normalized != normalize_for_search(inputs[0]) and valid_question(
            q.normalized
        ):
            inputs.append(q.normalized)
        if self.vectors is None:
            self.vectors = await rag.embedding_func(inputs, context="query")
        # A source can match both forms. Keep its best score, never count it twice.
        best = {}
        for text, vector in zip(inputs, self.vectors, strict=True):
            found = await rag.chunks_vdb.query(text, top_k=k, query_embedding=vector)
            # Native PGVectorStorage orders by cosine but omits its score.
            missing = [item["id"] for item in found if "distance" not in item]
            if missing:
                values = await rag.chunks_vdb.get_vectors_by_ids(missing)
            for item in found:
                uid = item["id"]
                if "distance" not in item:
                    if uid not in values:
                        continue
                    other = np.asarray(values[uid])
                    item = dict(item, distance=float(np.dot(vector, other) / (np.linalg.norm(vector) * np.linalg.norm(other))))
                if uid not in best or item["distance"] > best[uid]["distance"]:
                    best[uid] = item
        return sorted(best.values(), key=lambda item: -item["distance"])[:k]


async def _lookup(rag, book, vectors, limit, result, terms):
    result["embedding"] = rag.embedding_func.model_name
    candidates = await vectors.candidates(rag, limit)
    rows = (
        await rag.text_chunks.get_by_ids([c["id"] for c in candidates])
        if candidates
        else []
    )
    semantic = rag.embedding_func.model_name == MODEL
    retrieved = []
    scores = {}
    for candidate, row in zip(candidates, rows, strict=True):
        if row and row["full_doc_id"] == book.doc_id and row["content"] in book.by_text:
            item = book.by_text[row["content"]]
            retrieved.append(item)
            if semantic:
                scores[item["metadata"]["source_id"]] = float(candidate["distance"])
    suggestions = []
    for item in retrieved:
        if item["metadata"]["kind"] != "fact":
            if len(result["passages"]) < limit and (semantic or _overlap(item, terms)):
                result["passages"].append(item)
    # A whole matching label can be outside top-k when the question compares
    # several periods. Supplement vector hits with these named observations.
    candidates = {
        i["metadata"]["source_id"]: i
        for i in retrieved
        if i["metadata"]["kind"] == "fact"
    }
    for uid in book.subject_matches(terms):
        candidates.setdefault(uid, book.by_id[uid])
    for uid, item in candidates.items():
        if not vectors.question.accepts(item["metadata"]):
            continue
        similarity = scores.get(uid, 0)
        if score := _candidate_score(terms, item, similarity):
            if similarity:
                item = dict(item, similarity=similarity)
            suggestions.append((score, item))
    suggestions.sort(key=lambda pair: (-pair[0], -pair[1].get("similarity", 0)))
    if suggestions and _subject_coverage(terms, suggestions[0][1]["metadata"]):
        suggestions = [
            (score, item) for score, item in suggestions if score == suggestions[0][0]
        ]
    result["suggestions"] = [item for _, item in suggestions[:limit]]


def books_of(book):
    items = [book] if isinstance(book, StatisticalBook) else book
    books = list({b.doc_id: b for b in items}.values())
    if not books:
        raise ValueError("Select at least one book")
    return books


def file_usage(books):
    """Report original extraction separately from later searches and cached imports."""
    return [{"file": book.source, "usage": book.usage or None} for book in books]


async def review_links(book, folder, *, discover=False):
    """List locally saved proposals, optionally populating them via the existing graph."""
    books = books_of(book)
    if discover and len(books) > 1:
        graph = BookGraph(books, semantic_links=True)
        async with _graph_store(graph, Path(folder)):
            return graph.reviews.load()
    return LinkReviews(folder, books).load()


async def retrieve(
    book: StatisticalBook | list[StatisticalBook],
    folder: Path | LightRAG,
    query: str,
    limit: int = 5,
    *,
    interactive: bool = False,
    embedding: str = "local",
    llm: bool = False,
    graph: bool = True,
    semantic_links: bool = False,
    conversation: Conversation | None = None,
) -> dict:
    """Reuse existing per-book indexes. Only the selected collection shares a graph."""
    if limit < 1:
        raise ValueError("limit must be positive")
    books = books_of(book)
    if interactive and conversation is None:
        conversation = Conversation()
    live = folder if isinstance(folder, LightRAG) else None
    if live and len(books) != 1:
        raise ValueError("A live vector index belongs to one book")
    folder = Path(live.working_dir if live else folder)
    result = {
        "doc_id": books[0].doc_id,
        "records": sum(len(b.content_list) for b in books),
    }
    if any(b.usage for b in books):
        result["file_usage"] = file_usage(books)
    library = BookGraph(books, semantic_links=semantic_links) if graph else None
    async with AsyncExitStack() as stack:
        indexes = {books[0].doc_id: live} if live else {}

        async def prepare_graph():
            if library is not None and library.store is None:
                await stack.enter_async_context(_graph_store(library, folder))

        async def ask(question):
            if not valid_question(question):
                raise ValueError("Supply a short nonempty query")
            q = (
                conversation.resolve(books, question)
                if conversation is not None
                else interpret(question)
            )
            # Restrict retrieval at query time. Storage and document IDs always
            # refer to the whole book, even when an exact plan cannot be built.
            search_books = books
            if len(books) == 1:
                chapter = question_scope(
                    books[0], q.effective, q.series if q.anchor_book else ()
                )
                # A bare term may be a row (e.g. an economic activity) just
                # as easily as a chapter name. Only explicit scopes can
                # override a qualified dimension or a non-calendar period.
                if (
                    chapter
                    and (q.periods or re.search(r"\b(?:نشاط|activity)\b", q.normalized))
                    and not re.search(
                        r"\b(?:chapter|section|(?:ال)?(?:باب|فصل|قسم))\b", q.normalized
                    )
                ):
                    chapter = None
                if chapter:
                    search_books = [books[0].chapters.view(chapter)]
            if len(search_books) == 1 and not q.anchor_book:
                selected = search_books[0]
                if hits := _verified_source_lookup(selected, q):
                    hits.update(
                        doc_id=selected.doc_id,
                        book=selected.reference,
                        query=q.metadata,
                    )
                    result = await compose(selected, q.effective, hits, llm=False)
                    if conversation is not None:
                        conversation.remember(books, selected, result)
                    return result
            # A complete plan binds the published table, units and period before
            # semantic fallback. Conversation anchors and cross-book queries retain
            # their existing resolution and reviewed-link rules.
            if len(books) == 1 and not q.anchor_book and not q.steps:
                exact = trade_answer(search_books[0], q.effective)
                if exact is not None:
                    exact["query"] = {
                        "original": question,
                        "normalized": q.normalized,
                        "intent": "statistical",
                    }
                    if conversation is not None:
                        conversation.remember(books, books[0], exact)
                    return exact
            q = resolve_direct(search_books, q)
            # Prefer a resolved observation over a suggestion in an earlier book.
            reviews = (
                LinkReviews(folder, books).load()
                if library and not q.issue and not q.anchor_book
                else {}
            )
            reviewed = (
                (library.books, reviews)
                if any(r["status"] == "approved" for r in reviews.values())
                else None
            )
            # Prefer direct approved coverage before opening any vector store.
            plans = [
                (b, calculate(b, q, reviewed=reviewed))
                for b in search_books
                if not q.anchor_book or q.anchor_book == b.doc_id
            ]
            if q.steps:
                # Never assemble a response from unrelated editions or use
                # vector suggestions to supply a missing arithmetic operand.
                def coverage(plan):
                    return sum(bool(r.get("rows")) for r in plan[1].get("results", ()))

                plans.sort(
                    key=lambda plan: (
                        plan[1].get("reason") == "conflict",
                        bool(plan[1].get("review_ids")),
                        coverage(plan),
                    ),
                    reverse=True,
                )
                if (
                    len(plans) > 1
                    and not plans[0][1].get("review_ids")
                    and coverage(plans[0])
                    and coverage(plans[1]) == coverage(plans[0])
                ):
                    q = replace(q, issue="ambiguous_pair")
                    plans = [
                        (search_books[0], {"operation": "multi", "reason": q.issue})
                    ]
            else:
                plans.sort(key=lambda pair: not (pair[1] or {}).get("review_ids"))
            terms = _terms(q.normalized)
            pending = []
            for selected, analysis in plans:
                hits = _resolve(selected, q, limit, analysis, terms)
                if q.steps or q.issue or hits["matching_cells"]:
                    break
                if q.anchor_book:
                    hits["analysis"] = analysis or {"reason": "missing_period"}
                    break
                pending.append((selected, hits))
            else:
                # Every book missed. Keep the first suggestion, then first prose hit.
                vectors = _QueryVectors(q)
                selected, hits = pending[0]
                for candidate, fallback in pending:
                    index = indexes.get(candidate.doc_id)
                    context = (
                        nullcontext(index)
                        if index
                        else _indexed(
                            books[0] if candidate.chapter else candidate,
                            folder,
                            embedding,
                        )
                    )
                    async with context as rag:
                        await _lookup(rag, candidate, vectors, limit, fallback, terms)
                    if fallback["suggestions"]:
                        selected, hits = candidate, fallback
                        break
                    if fallback["passages"] and not hits["passages"]:
                        selected, hits = candidate, fallback
            hits.update(
                doc_id=selected.doc_id, book=selected.reference, query=q.metadata
            )
            if (hits["analysis"] or {}).get("review_ids"):
                hits["graph"] = {
                    "books": len(books),
                    "conflicts": int(hits["analysis"].get("reason") == "conflict"),
                    "related": [],
                    "total_related": 0,
                    "approved_links": hits["analysis"]["review_ids"],
                }
            elif (
                library
                and not q.issue
                and not q.periods  # The graph only constrains calendar years.
                and (not (q.anchor_book or q.steps) or hits["matching_cells"])
                and (len(books) > 1 or not (hits["analysis"] or {}).get("rows"))
            ):
                await prepare_graph()
                seeds = result_cells(selected, hits)
                years = _years(terms)
                if (hits["analysis"] or {}).get("rows"):
                    years = {str(row["year"]) for row in hits["analysis"]["rows"]}
                hits["graph"] = await library.expand(selected, seeds, years, limit)
            if selected.chapter:
                hits["chapter"] = selected.chapter.metadata
            result = await compose(selected, q.effective, hits, llm=llm)
            if conversation is not None:
                conversation.remember(books, selected, result)
            return result

        if interactive or not query.strip():
            for b in books:
                if b.doc_id in indexes:
                    continue
                indexes[b.doc_id] = await stack.enter_async_context(
                    _indexed(b, folder, embedding)
                )
            await prepare_graph()
            if library:
                result["graph_workspace"] = library.store.workspace
        if interactive:
            print(
                f"تمت فهرسة {result['records']} سجلًا. اكتب سؤالك، أو :clear لمسح السياق، أو اضغط Enter للخروج."
            )
            while True:
                try:
                    question = (await asyncio.to_thread(input, "> ")).strip()
                except EOFError:
                    break
                if not question:
                    break
                if question == ":clear":
                    conversation.clear()
                    print("تم مسح سياق المحادثة.")
                    continue
                hits = await ask(question)
                print(hits["answer"])
                if hits["answer_status"] == "openai":
                    continue
                if hits.get("analysis"):
                    print(json.dumps(hits["analysis"], ensure_ascii=False, indent=2))
                print(f"عدد الخلايا المطابقة {hits['matching_cells']}")
                for fact in hits["facts"]:
                    print(
                        f"PDF {fact['source_page']} | {fact['table_ref']} | {fact['text']}"
                    )
                    if prior := fact.get("previous_year"):
                        print(
                            f"  {prior['year']} | {prior['value']} | PDF {prior['source_page']}"
                        )
                for hit in hits["suggestions"]:
                    print("اقتراح |", hit["text"])
                for passage in hits["passages"]:
                    print("سياق |", passage["text"])
        if query.strip():
            result.update(await ask(query))
        return result


def source_parser(description, *, optional=False):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument(
        "source",
        nargs="?" if optional else None,
        type=Path,
        help="اختر ملف PDF أو ZIP أو pre_ingestion.json",
    )
    parser.add_argument("--config", type=Path, help="ملف إعداد نماذج ONNX لقراءة PDF")
    parser.add_argument(
        "--pages", default="", help="أرقام صفحات PDF ابتداءً من 1، مثل 176,211"
    )
    parser.add_argument(
        "--also",
        type=Path,
        action="append",
        default=[],
        help="كتاب إضافي، ويمكن تكرار الخيار",
    )
    parser.add_argument("--index", type=Path, default=DEFAULT_INDEX)
    return parser


def read_sources(options):
    items = (
        [
            StatisticalBook.read(
                options.source, config=options.config, pages=options.pages
            )
        ]
        if options.source
        else []
    )
    items.extend(StatisticalBook.read(p, config=options.config) for p in options.also)
    return books_of(items) if items else None


def main():
    parser = source_parser(__doc__)
    parser.add_argument(
        "--embedding",
        choices=("local", "openai"),
        default="local",
        help="اختيار OpenAI يرسل النصوص المسموح بها والأسئلة للبحث الدلالي.",
    )
    parser.add_argument(
        "--llm",
        action="store_true",
        help="إرسال السؤال والحقائق الموثّقة إلى OpenAI لصياغة الإجابة بالعربية.",
    )
    parser.add_argument(
        "--no-graph",
        action="store_true",
        help="إيقاف البحث في الرسم البياني",
    )
    parser.add_argument(
        "--semantic-links",
        action="store_true",
        help="اقتراح روابط دلالية بين المؤشرات المتوافقة عبر OpenAI.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--query", default="")
    mode.add_argument(
        "--interactive",
        action="store_true",
        help="فهرسة الكتب مرة واحدة وطرح أكثر من سؤال",
    )
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument(
        "--output", type=Path, help="حفظ النتيجة بصيغة JSON بترميز UTF-8"
    )
    options = parser.parse_args()
    book = read_sources(options)
    result = asyncio.run(
        retrieve(
            book,
            options.index,
            options.query,
            options.limit,
            interactive=options.interactive,
            embedding=options.embedding,
            llm=options.llm,
            graph=not options.no_graph,
            semantic_links=options.semantic_links,
        )
    )
    payload = json.dumps(result, ensure_ascii=False, indent=2)
    if options.output:
        with options.output.open("x", encoding="utf-8") as out:
            out.write(payload + "\n")
    print(payload)


if __name__ == "__main__":
    main()

"""Offline checks for the standalone statistical assistant."""

import asyncio
import json
from dataclasses import replace
from pathlib import Path

import pytest
from s3dyeh import Block, Page, ParseResult, Table

from realknowledgehub_rag.books import StatisticalBook
from realknowledgehub_rag.query import calculate
from realknowledgehub_rag.retrieval import local_rag, retrieve, search


def report():
    rows = [
        ["Item", "2024⁽¹⁾", "2023", "البيان"],
        ["Merchandise Exports", "25,054", "22,896", "الصادرات السلعية"],
        ["Merchandise Imports", "16,851", "15,065", "الواردات السلعية"],
    ]
    blocks = [
        Block(1, "units", None, "مليون ر.ع\nMn. R.O", role="unit"),
        Table(1, "trade", None, "", rows, 1, [], "trade.csv"),
        Block(1, "note", None, "مبدئي⁽¹⁾\n⁽¹⁾ Provisional"),
    ]
    return ParseResult(
        [Page(0, "", "extracted", blocks, outline=("Trade",))],
        document_id="a" * 64,
        source_title="Book title",
        page_sources=((176, 0, 200),),
    )


def test_one_cell_one_chunk_with_page_period_and_provenance(tmp_path):
    doc = report()
    evidence = doc.pre_ingest()
    book = StatisticalBook.from_evidence(evidence, "report.pdf")
    assert all(row["page_idx"] == 175 for row in book.content_list)
    assert len(book.by_text) == len(book.content_list)
    assert all("Book title" not in item["text"] for item in book.content_list)
    (item,) = [c for c in book.content_list if c["metadata"].get("value") == "25,054"]
    assert "22,896" not in item["text"] and "2023" not in item["text"]
    meta = item["metadata"]
    assert meta["currency"] == "OMR" and meta["normalized_value"] == "25054000000"
    assert meta["year"] == 2024 and meta["data_status"] == "provisional"
    assert meta["table_ref"] == "T1.1" and meta["citation"]
    assert (
        book.related_facts(meta["source_id"], "previous_year")[0]["value"] == "22,896"
    )
    assert not book.search_facts("الصادرات السلعية 2023 25054")
    path = tmp_path / "book.json"
    evidence.save(path)
    assert StatisticalBook.read(path).content_list == book.content_list
    archive = tmp_path / "book.zip"
    archive.write_bytes(doc.render("zip"))
    assert StatisticalBook.read(archive).content_list == book.content_list


def test_retrieval_json_round_trip_preserves_sources_and_calculations(tmp_path):
    doc = report().pre_ingest()
    full = StatisticalBook.from_evidence(doc, "trade.pdf")
    path = tmp_path / "trade.clean.pre_ingestion.json"
    doc.save(path, detailed=False)
    book = StatisticalBook.read(path)
    assert full.content_list == book.content_list
    assert book.visual_evidence_audit == full.visual_evidence_audit
    assert book.visual_evidence_audit["tables"][0]["cells"] == doc.tables[0]["cells"]
    assert len(book.content_list) == len(book.released_facts) == 4
    assert not book.prose
    assert all(
        "row " not in i["text"] and "column " not in i["text"]
        for i in book.content_list
    )
    assert calculate(book, "مجموع الواردات السلعية 2023 و2024")["sum"] == "31916"
    (cell,) = book.search_facts("الصادرات السلعية 2024")
    assert cell["data_status"] == "provisional"
    assert book.previous_year(cell["id"])["value"] == "22,896"


def test_terra_text_merges_into_one_passage_and_persists_audit(tmp_path):
    page = Page(0, "", "needs_ocr", [
        Block(1, "line", (20, 20, 250, 40), "وساهمت إمارة أبوظبي في عام بنسبة"),
        Block(1, "wrong", (20, 60, 250, 80), "النسبة 12.34"),
        Block(1, "title", (20, 100, 250, 120), "إتاج الماه المحلاة"),
    ], 300, 400)
    review = {"locator": "page:1:text-review", "page": 1, "task": "text", "status": "candidate", "model": "gpt-6.1-terra",
              "segments": [
                  {"text": "2011", "bbox": [140, 20, 175, 40], "relationship": "alternative_reading", "local_locators": ["line"]},
                  {"text": "60 %", "bbox": [40, 20, 70, 40], "relationship": "alternative_reading", "local_locators": ["line"]},
                  {"text": "60 %", "bbox": [40, 20, 70, 40], "relationship": "alternative_reading", "local_locators": ["line"]},
                  {"text": "النسبة 1234", "bbox": [20, 60, 250, 80], "relationship": "alternative_reading", "local_locators": ["wrong"]},
                  {"text": "إنتاج المياه المحلاة", "bbox": [20, 100, 250, 120], "relationship": "alternative_reading", "local_locators": ["title"]},
                  {"text": "المصدر وزارة الطاقة", "bbox": [20, 150, 250, 170], "relationship": "new_text"},
              ]}
    visual_review = {"locator": "page:1:visual-review", "page": 1, "task": "table", "status": "incomplete",
                     "model": "gpt-6.1-terra", "cells": [["unverified", "98765"]]}
    doc = ParseResult([page], document_id="b" * 64, vision_reviews=(review, visual_review))
    evidence = doc.pre_ingest()
    book = StatisticalBook.from_evidence(evidence, "water.pdf")
    compact = StatisticalBook.from_evidence(evidence.retrieval_dict(), "water.pdf")
    assert book.content_list == compact.content_list
    assert compact.text_reviews == book.text_reviews and compact.text_merge == book.text_merge
    assert compact.visual_evidence_audit == book.visual_evidence_audit == {
        "tables": [], "figures": [], "reviews": [visual_review]}
    assert not any("98765" in p["text"] for p in compact.content_list)
    (line,) = [p for p in book.content_list if "أبوظبي" in p["text"]]
    assert line["text"].count("60 %") == line["text"].count("2011") == 1
    assert len(line["metadata"]["text_recovery"]) == 2
    assert not any("1234" in p["text"] for p in book.content_list)
    assert any("إنتاج المياه المحلاة" in p["text"] and "إتاج" not in p["text"] for p in book.content_list)
    assert any("المصدر وزارة الطاقة" in p["text"] for p in book.content_list)
    assert any(r.get("reason") == "conflicting_numbers" for r in book.text_merge)
    assert doc.pages[0].blocks[2].text == "إتاج الماه المحلاة"
    assert not book.released_facts

    async def run():
        rag = local_rag(tmp_path, compact)
        try:
            await compact.insert(rag)
            await compact.insert(rag)
            status = await rag.doc_status.get_by_id(book.doc_id)
            assert status["chunks_count"] == len(book.content_list)
            rows = await rag.text_chunks.get_by_ids(status["chunks_list"])
            assert sum("60 %" in row["content"] for row in rows) == 1
            assert any(row.get("text_recovery") for row in rows)
            stored = await rag.full_docs.get_by_id(book.doc_id)
            assert stored["text_reviews"] == book.text_reviews and stored["text_merge"] == book.text_merge
            assert stored["visual_evidence_audit"] == compact.visual_evidence_audit
        finally:
            await rag.finalize_storages()

    asyncio.run(run())


def test_verified_terra_grid_and_conflicting_text_answer_from_printed_sources(tmp_path):
    old = "الحد المسموح به للغاز 2 جزء بالمليون"
    recovered = "الحد المسموح به للغاز 20 جزء بالمليون"
    text_review = {"locator": "page:1:text-review", "page": 1, "task": "text", "status": "candidate",
                   "model": "gpt-6.1-terra", "image_sha256": "1" * 64, "segments": [
                       {"text": recovered, "bbox": [20, 20, 250, 40], "relationship": "alternative_reading", "local_locators": ["line"]}]}
    chart_rows = [["الإمارة", "2025 (%)"], ["دبي", "30%"], ["أبوظبي", "70%"]]
    chart_review = {"locator": "page:2:figure:1", "task": "chart", "status": "candidate", "model": "gpt-6.1-terra",
                    "cells": chart_rows, "verified_grid": {"locator": "chart-table", "cells": chart_rows,
                        "method": "independent_full_page_visual_reading", "source_kind": "chart"}}
    doc = ParseResult([Page(0, "", "needs_ocr", [Block(1, "line", (20, 20, 250, 40), old)], 300, 400),
                       Page(1, "", "extracted", [Block(2, "caption", None, "شكل 1: التوزيع النسبي للمياه المنتجة حسب الإمارة 2025", role="caption"),
                           Table(2, "chart-table", (20, 100, 250, 200), "", chart_rows, 1, [["الإمارة"], ["2025", "%"]], "chart.csv")], 300, 400)],
                      document_id="c" * 64, vision_reviews=(text_review, chart_review))
    initial = doc.pre_ingest().retrieval_dict()
    (pending,) = initial["text_review_audit"]["decisions"]
    assert pending["status"] == "withheld"
    target = next(p for p in initial["passages"] if p["text"] == old)
    text_review["verified_reconciliations"] = [{"id": pending["id"], "image_sha256": pending["image_sha256"], "action": "replace",
        "source_context": "printed note", "passage_id": target["id"], "previous": "stale", "text": recovered}]
    assert doc.pre_ingest().retrieval_dict()["text_review_audit"]["decisions"][0]["status"] == "withheld"
    text_review["verified_reconciliations"][0]["previous"] = old
    evidence = doc.pre_ingest()
    book = StatisticalBook.from_evidence(evidence.retrieval_dict(), "reviewed.json")
    assert book.content_list == StatisticalBook.from_evidence(evidence, "reviewed.json").content_list
    assert book.text_merge[0]["status"] == "reviewed_replace"

    async def run():
        rag = local_rag(tmp_path, book)
        try:
            await book.insert(rag)
            chart = await retrieve(book, rag, "حسب شكل التوزيع النسبي للمياه المنتجة كم نسبة دبي 2025؟", graph=False)
            assert chart["facts"][0]["value"] == "30%" and chart["sources"][0]["page"] == 2
            assert chart["sources"][0]["source_recovery"]["task"] == "chart"
            text = await retrieve(book, rag, "كم الحد المسموح به للغاز؟", graph=False)
            assert recovered in text["answer"] and text["sources"][0]["page"] == 1
            future = await retrieve(book, rag, "حسب شكل التوزيع النسبي للمياه المنتجة كم نسبة دبي 2026؟", graph=False)
            assert not future.get("source_lookup")
        finally:
            await rag.finalize_storages()

    asyncio.run(run())


def test_damaged_column_and_held_rows_do_not_reenter_from_audit_fields():
    rows = [
        ["Item", "2024", "2023"],
        ["East", "5101", "30"],
        ["West", "7302", "40"],
        ["Total", "9999", "70"],
    ]
    doc = ParseResult(
        [Page(0, "", "extracted", [Table(1, "t", None, "", rows, 1, [], "t.csv")])]
    )
    data = doc.pre_ingest().to_dict()
    data["chunks"][0]["embedding_text"] = "UNSAFE-COPY"
    data["passages"][0]["requires_review"] = True
    book = StatisticalBook.from_evidence(data, "case.json")
    assert {item["metadata"]["value"] for item in book.content_list} == {"40", "70"}
    assert all(
        "UNSAFE-COPY" not in item["text"] and "9999" not in item["text"]
        for item in book.content_list
    )
    assert not book.search_facts("East")
    data["tables"][0]["review_scope"] = "table"
    with pytest.raises(ValueError, match="No released"):
        StatisticalBook.from_evidence(data, "case.json")


def test_distinct_books_and_revisions_and_source_linebreaks():
    data = report().pre_ingest().to_dict()
    a = StatisticalBook.from_evidence(data, "first.json")
    data["document"]["id"] = "b" * 64
    b = StatisticalBook.from_evidence(data, "second.json")
    assert a.doc_id != b.doc_id
    assert a.content_list[0]["text"] != b.content_list[0]["text"]
    # A standalone passage changes the index, whereas a unit label is metadata.
    data["passages"].insert(
        0,
        dict(
            id="prose",
            text="First&#10;&#10;second\n\nthird",
            section_path=[],
            role="text",
            source_page=176,
            citation="p176",
        ),
    )
    c = StatisticalBook.from_evidence(data, "second.json")
    assert b.doc_id != c.doc_id
    assert "\n\n" not in c.content_list[0]["text"]
    data["schema"] = "wrong"
    with pytest.raises(ValueError, match="pre_ingestion"):
        StatisticalBook.from_evidence(data, "broken.json")


def test_annual_statistics_require_complete_series():
    book = StatisticalBook.from_evidence(report().pre_ingest(), "trade.pdf")
    growth = calculate(book, "كم معدل نمو الصادرات السلعية من ٢٠٢٣ إلى ٢٠٢٤؟")
    assert growth["difference"] == "2158"
    assert growth["percent_change"] == "9.425227"
    assert all(r["citation"] and r["source_page"] == 176 for r in growth["rows"])
    assert calculate(book, "compare merchandise imports 2024")["difference"] == "1786"
    assert calculate(book, "مجموع الواردات السلعية 2023 و2024")["sum"] == "31916"
    assert (
        calculate(book, "average merchandise imports 2023 to 2024")["average"]
        == "15958.000000"
    )
    assert calculate(book, "رتب الصادرات السلعية")["rows"][0]["year"] == 2024
    assert calculate(book, "lowest merchandise exports")["rows"][0]["year"] == 2023
    assert (
        calculate(book, "sum merchandise imports 2022 to 2024")["reason"]
        == "incomplete"
    )
    assert calculate(book, "sum merchandise imports")["reason"] == "specify_years"
    assert calculate(book, "growth merchandise 2024")["reason"] == "ambiguous"
    assert calculate(book, "Merchandise Exports 2024") is None


def test_pdf_comparison_baselines_and_filtered_ranks():
    rows = [
        ["Item", "2022", "2023", "2024"],
        ["Trade", "91", "0", "5"],
        ["Other", "1", "3", "9"],
    ]
    doc = ParseResult(
        [Page(0, "", "extracted", [Table(1, "t", None, "", rows, 1, [], "t.csv")])]
    )
    evidence = doc.pre_ingest()
    book = StatisticalBook.from_evidence(evidence, "trade.pdf")
    assert calculate(book, "growth Trade 2024")["percent_change"] is None
    assert [r["rank"] for r in calculate(book, "rank Trade 2023 to 2024")["rows"]] == [
        1,
        2,
    ]
    for measure in evidence.analytics["measures"]:
        measure["unit"] = {"unit_kind": "percent"}
    assert calculate(book, "growth Trade 2024")["percentage_points"] == "5"
    assert calculate(book, "sum Trade 2023 to 2024")["reason"] == "non_additive"


def test_chat_calculation_keeps_sources_without_openai(tmp_path, monkeypatch):
    from realknowledgehub_rag import chat as ui

    def unexpected(*args, **kwargs):
        pytest.fail("A resolved numeric operation must stay local")

    from realknowledgehub_rag import retrieval

    monkeypatch.setattr(retrieval, "local_rag", unexpected)
    book = StatisticalBook.from_evidence(report().pre_ingest(), "trade.pdf")
    history, text, rows, hits = asyncio.run(
        ui.answer(book, "نمو الصادرات السلعية ٢٠٢٤", [], True, tmp_path)
    )
    assert not text and "9.43%" in history[-1]["content"]
    assert [r[2] for r in rows] == ["22,896", "25,054"]
    assert all(r[6] == "176" for r in rows)
    assert hits["analysis"]["rows"][0]["citation"]
    assert hits == asyncio.run(
        retrieval.retrieve(
            book, tmp_path, "نمو الصادرات السلعية ٢٠٢٤", embedding="openai"
        )
    )
    assert not list(tmp_path.iterdir())


def test_chat_analyses_unresolved_question_once(tmp_path, monkeypatch):
    from unittest.mock import Mock

    from realknowledgehub_rag import chat as ui
    from realknowledgehub_rag import retrieval

    analyse = Mock(wraps=calculate)
    monkeypatch.setattr(retrieval, "calculate", analyse)
    book = StatisticalBook.from_evidence(report().pre_ingest(), "trade.pdf")
    question = "growth merchandise 2024"
    _, _, _, result = asyncio.run(ui.answer(book, question, [], False, tmp_path))
    analyse.assert_called_once()
    assert analyse.call_args.args[0] is book
    assert analyse.call_args.args[1].original == question
    assert result["analysis"]["reason"] == "ambiguous"


def test_llm_composes_from_calculation_with_local_citations(tmp_path, monkeypatch):
    import httpx
    import openai

    from realknowledgehub_rag import chat as ui
    from realknowledgehub_rag import provider
    from realknowledgehub_rag.retrieval import retrieve

    requests = []

    def handle(request):
        body = json.loads(request.content)
        requests.append(body)
        assert request.url.path == "/v1/responses"
        assert body["store"] is False
        assert "Arabic" in body["instructions"]
        assert body["model"] == "gpt-4.1-mini"
        assert "trade.pdf" not in body["input"] and "Book title" not in body["input"]
        payload = json.loads(body["input"])
        assert payload["fields"]["growth"] == "9.43%"
        assert "25,054" in payload["fields"]["end"]
        assert "22,896" in payload["fields"]["start"]
        draft = dict(
            supported=True,
            before_subject="تغيّرت",
            before_start="من",
            before_end="إلى",
            before_difference="بفارق",
            before_growth="ونمو",
            **payload["fields"],
        )
        assert set(body["text"]["format"]["schema"]["required"]) == set(draft)
        return httpx.Response(
            200,
            json={
                "id": "resp_test",
                "object": "response",
                "status": "completed",
                "model": body["model"],
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "id": "msg_test",
                        "status": "completed",
                        "content": [
                            {
                                "type": "output_text",
                                "text": json.dumps(draft),
                                "annotations": [],
                            }
                        ],
                    }
                ],
            },
        )

    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_ANSWER_MODEL", "gpt-4.1-mini")
    monkeypatch.setattr(
        provider,
        "client",
        lambda key: openai.AsyncOpenAI(
            api_key=key,
            base_url="https://api.openai.com/v1",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle)),
        ),
    )
    book = StatisticalBook.from_evidence(report().pre_ingest(), "trade.pdf")
    q = "نمو الصادرات السلعية 2024"
    hits = asyncio.run(retrieve(book, tmp_path, q, llm=True))
    assert hits["answer_status"] == "openai"
    assert len(hits["sources"]) == 1
    assert len(hits["sources"][0]["cell_ids"]) == 2
    assert all(
        x in hits["answer"] for x in ("9.43%", "Book title", "T1.1", "ص 176", "25,054")
    )
    history, _, _, chat_hits = asyncio.run(
        ui.answer(book, q, [], False, tmp_path, llm=True)
    )
    assert history[-1]["content"] == hits["answer"] == chat_hits["answer"]
    assert len(requests) == 2


@pytest.mark.parametrize(
    "prefix",
    [
        "٩٩٩",
        "⁷",
        "[1]",
        "صفحة أخرى",
        "https://fake",
        "[[value]]",
        "في عام",
        "in year",
        None,
    ],
)
def test_draft_cannot_add_numbers_or_references(prefix):
    from realknowledgehub_rag.answers import _render

    with pytest.raises(ValueError):
        _render(
            dict(
                supported=True,
                before_subject="The",
                before_value=prefix,
                subject="exports",
                value="500 in 2024",
            ),
            {"subject": "exports", "value": "500 in 2024"},
        )


def test_draft_cannot_suppress_required_fields():
    from realknowledgehub_rag.answers import _render

    with pytest.raises(ValueError):
        _render(dict(supported=True, before_value="was", value="510"), {"value": "500"})
    with pytest.raises(ValueError):
        _render(
            dict(supported=True, before_subject="The", subject="trade"),
            {"subject": "trade", "value": "400"},
        )
    with pytest.raises(ValueError):
        _render(dict(supported=False, before_subject="The"), {"subject": "trade"})


def test_generation_guards_and_fallback(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock

    from realknowledgehub_rag import answers
    from realknowledgehub_rag.retrieval import retrieve

    book = StatisticalBook.from_evidence(report().pre_ingest(), "trade.pdf")
    draft = AsyncMock(side_effect=ValueError("do not expose provider errors"))
    monkeypatch.setattr(answers, "_draft", draft)

    async def run():
        for q in (
            "growth merchandise 2024",
            "Merchandise Exports 2023 25054",
            "outbound goods",
        ):
            result = await retrieve(book, tmp_path, q, llm=True)
            assert result["answer_status"] == "insufficient"
        draft.assert_not_awaited()
        result = await retrieve(book, tmp_path, "Merchandise Exports 2024", llm=True)
        draft.assert_awaited_once()
        assert result["answer_status"] == "fallback"
        assert "25,054" in result["answer"] and "176" in result["answer"]
        assert "provider errors" not in result["answer"]

    asyncio.run(run())


def test_real_local_pipeline(tmp_path: Path):
    async def run():
        book = StatisticalBook.from_evidence(report().pre_ingest(), "trade.pdf")
        rag = local_rag(tmp_path, book)
        try:
            assert await book.insert(rag) == book.doc_id
            exact = await search(
                rag, book, "كم بلغت الصادرات السلعية في ٢٠٢٤ بمليون ريال عماني؟"
            )
            (hit,) = exact["facts"]
            assert (
                hit["value"] == "25,054" and hit["previous_year"]["value"] == "22,896"
            )
            assert hit["previous_year"]["normalized_change_to_current"] == "2158000000"
            assert not exact["suggestions"]
            broad = await search(
                rag, book, "What were the country's merchandise exports in 2024?"
            )
            assert (
                not broad["facts"]
                and broad["suggestions"][0]["metadata"]["value"] == "25,054"
            )
            miss = await search(rag, book, "Merchandise Exports 2023 25054")
            assert not miss["facts"] and not miss["suggestions"]
            for query in (
                "Merchandise Exports 2024 USD",
                "الصادرات السلعية ٢٠٢٤ بالدولار",
                "Merchandise Exports 2024 %",
            ):
                wrong_unit = await search(rag, book, query)
                assert not wrong_unit["facts"] and not wrong_unit["suggestions"]
            assert (await search(rag, book, "Merchandise Exports 2024 OMR"))["facts"]
            status = await rag.doc_status.get_by_id(book.doc_id)
            assert status["metadata"]["vector_only"]
            assert await book.insert(rag) == book.doc_id
        finally:
            await rag.finalize_storages()

    asyncio.run(run())
    files = list(tmp_path.glob("**/kv_store_text_chunks.json"))
    records = json.loads(files[0].read_bytes())
    assert len(records) == 4 and all(r["page_idx"] == 175 for r in records.values())
    assert all(
        "2024" in r["content"] or "2023" in r["content"] for r in records.values()
    )


def test_native_storage_retry_and_repair(tmp_path, monkeypatch):
    """A failed write must not commit a book or charge again for successful vectors."""
    from lightrag import LightRAG

    async def run():
        book = StatisticalBook.from_evidence(report().pre_ingest(), "trade.pdf")
        rag = local_rag(tmp_path, book)
        assert isinstance(rag, LightRAG)

        async def fail(*args, **kwargs):
            pytest.fail("No re-embedding or generation expected")

        async def interrupted(*args, **kwargs):
            raise OSError("interrupted")

        try:
            with monkeypatch.context() as patch:
                patch.setattr(rag.text_chunks, "upsert", interrupted)
                with pytest.raises(OSError, match="interrupted"):
                    await book.insert(rag)
                assert not await rag.doc_status.get_by_id(book.doc_id)
            monkeypatch.setattr(rag.chunks_vdb, "upsert", fail)
            assert await book.insert(rag) == book.doc_id
            status = await rag.doc_status.get_by_id(book.doc_id)
            ids = status["chunks_list"]
            assert len(ids) == len(book.content_list)
            rows = await rag.text_chunks.get_by_ids(ids)
            for row, item in zip(rows, book.content_list, strict=True):
                assert row["page_idx"] == item["page_idx"]
                assert row["source_id"] == item["metadata"]["source_id"]
                assert row["content"] == item["text"]
            await rag.text_chunks.delete([ids[0]])
            await book.insert(rag)
            assert (await rag.text_chunks.get_by_id(ids[0]))["content"] == rows[0][
                "content"
            ]
        finally:
            await rag.finalize_storages()

    asyncio.run(run())


def test_direct_pdf_keeps_layout_and_ocr_settings(tmp_path, monkeypatch):
    from realknowledgehub_rag import books

    config = tmp_path / "pdf.config.json"
    config.write_text('{"version":1}')
    monkeypatch.setattr(books, "PDF_CONFIG", config)
    calls = []

    def parse(path, **options):
        calls.append(options)
        return report()

    monkeypatch.setattr(books, "parse", parse)
    path = tmp_path / "report.pdf"
    first = StatisticalBook.read(path, pages="176")
    override = tmp_path / "custom.json"
    second = StatisticalBook.read(path, config=override)
    assert first.doc_id == second.doc_id
    assert [call["config"] for call in calls] == [config, override]
    assert calls[0].get("tier", "auto") == "auto"
    assert calls[0]["page_range"] == "176"
    assert calls[0].get("layout_pages", "auto") == "auto"
    assert calls[0]["ocr_mode"] == "auto"
    assert calls[0]["preserve_styles"]


def test_pdf_visual_review_uses_rag_provider_key(tmp_path, monkeypatch):
    from realknowledgehub_rag import books

    config = tmp_path / "pdf.config.json"
    config.write_text('{"version":1,"vllm":{"enabled":true,"pageContext":true}}')
    keys_requested = []

    def key():
        keys_requested.append(True)
        return "test-rag-key"

    monkeypatch.setattr(books.provider, "api_key", key)
    calls = []

    def parse(path, **options):
        calls.append(options)
        return report()

    monkeypatch.setattr(books, "parse", parse)
    StatisticalBook.read(tmp_path / "report.pdf", config=config)
    assert keys_requested == []
    assert calls[0]["vllm"].model == "gpt-6.1-terra"
    assert calls[0]["vllm"].page_context is True
    config.write_text('{"version":1}')
    StatisticalBook.read(tmp_path / "report.pdf", config=config)
    assert keys_requested == []
    assert "vllm" not in calls[1]


def test_chat_builds_with_local_review_controls(tmp_path):
    from realknowledgehub_rag.chat import build_app

    app = build_app(None, tmp_path)
    config = [
        component["props"].get(key)
        for component in app.get_config_file()["components"]
        for key in ("value", "label")
    ]
    assert "مراجعة الروابط الدلالية" in config
    assert "اعتماد الرابط" in config and "رفض الرابط" in config
    assert any(isinstance(label, str) and "OpenAI" in label for label in config)


def test_openai_semantic_lookup_cache_and_numeric_constraints(tmp_path, monkeypatch):
    import httpx
    import openai

    from realknowledgehub_rag import embeddings as se
    from realknowledgehub_rag.retrieval import retrieve

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(se.provider, "ENV_FILE", tmp_path / ".env")
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        se.openai_embeddings()
    se.provider.ENV_FILE.write_text("OPENAI_API_KEY=test-only\n")
    requests = []

    def handle(req):
        assert req.url == "https://api.openai.com/v1/embeddings"
        assert req.headers["authorization"] == "Bearer test-only"
        body = json.loads(req.content)
        assert body["model"] == se.MODEL
        data = []
        for i, text in enumerate(body["input"]):
            requests.append(text)
            assert "[PDF " not in text
            v = [0.0] * se.DIMENSIONS
            v[int("Merchandise Exports" in text or "outbound" in text)] = 1.0
            data.append(dict(embedding=v, index=i, object="embedding"))
        return httpx.Response(
            200,
            json=dict(
                data=data[::-1],
                model=se.MODEL,
                object="list",
                usage=dict(prompt_tokens=1, total_tokens=1),
            ),
        )

    sdk = openai.AsyncOpenAI
    monkeypatch.setattr(
        openai,
        "AsyncOpenAI",
        lambda **kw: sdk(
            **kw, http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle))
        ),
    )
    book = StatisticalBook.from_evidence(report().pre_ingest(), "trade.pdf")

    async def run():
        result = await retrieve(
            book, tmp_path, "outbound goods 2024", embedding="openai"
        )
        assert not result["facts"]
        assert [r["metadata"]["value"] for r in result["suggestions"]] == ["25,054"]
        assert result["embedding"] == se.MODEL
        assert len(requests) == len(book.content_list) + 1
        result = await retrieve(
            book, tmp_path, "outbound goods 2023 25054", embedding="openai"
        )
        assert not result["suggestions"]
        assert len(requests) == len(book.content_list) + 2
        dialect = "بغيت أعرف شكثر outbound goods في ٢٠٢٤"
        mixed = await retrieve(book, tmp_path, dialect, embedding="openai")
        assert requests[-2:] == [dialect, "كم outbound goods في 2024"]
        assert mixed["query"]["original"] == dialect
        assert [s["metadata"]["value"] for s in mixed["suggestions"]] == ["25,054"]
        assert not mixed["facts"]

    asyncio.run(run())


def edition(letter, page):
    return (
        replace(
            report(),
            document_id=letter * 64,
            source_title="Book " + letter,
            page_sources=((page, 0, 200),),
        )
        .pre_ingest()
        .to_dict()
    )


def test_exact_cell_in_later_book_skips_all_vectors(tmp_path, monkeypatch):
    from realknowledgehub_rag import retrieval

    def unexpected(*args, **kwargs):
        pytest.fail("An exact cell must not open a vector index")

    monkeypatch.setattr(retrieval, "local_rag", unexpected)
    earlier = edition("a", 11)
    earlier["table_facts"] = [
        f for f in earlier["table_facts"] if f.get("year") != 2024
    ]
    first = StatisticalBook.from_evidence(earlier, "alpha.pdf")
    second = StatisticalBook.from_evidence(edition("b", 34), "beta.pdf")
    hits = asyncio.run(
        retrieve(
            [first, second], tmp_path, "Merchandise Exports 2024", embedding="openai"
        )
    )
    assert hits["embedding"] is None
    assert hits["book"] == second.reference
    assert hits["facts"][0]["source_page"] == 34
    assert hits["graph"]["books"] == 2
    assert hits["facts"][0]["previous_year"]["value"] == "22,896"
    assert not list(tmp_path.rglob("vdb_*.json"))


@pytest.mark.parametrize(
    "query, unit",
    [
        ("بالدينار الكويتي", "KWD"),
        ("Canadian dollars", "CAD"),
        ("بالدولار الكندي", "CAD"),
        ("ر.ع", "OMR"),
        ("omr", "OMR"),
        ("بالدولار", "USD"),
        ("٥٪", "percent"),
        ("EUR", "EUR"),
    ],
)
def test_pdf_currency_and_percentage_filters(query, unit):
    from realknowledgehub_rag.language import requested_units

    assert requested_units(query) == {unit}


def test_exact_context_uses_only_released_prose(tmp_path):
    data = edition("a", 11)
    query = "Merchandise Exports 2024"
    for uid, text, blocked in (
        ("near", "Merchandise exports use preliminary data.", False),
        ("exact", "Merchandise Exports 2024 are provisional.", False),
        ("blocked", "Merchandise Exports 2024 withheld.", True),
    ):
        data["passages"].append(
            dict(
                id=uid,
                text=text,
                normalized_text=text.lower(),
                section_path=[],
                role="paragraph",
                source_page=11,
                citation=uid,
                requires_review=blocked,
            )
        )
    book = StatisticalBook.from_evidence(data, "alpha.pdf")
    hits = asyncio.run(retrieve(book, tmp_path, query, graph=False))
    assert hits["embedding"] is None and hits["matching_cells"] == 1
    assert [p["metadata"]["source_id"] for p in hits["passages"][:2]] == [
        "exact",
        "near",
    ]
    assert "blocked" not in book.by_id


def test_shared_lightrag_graph_persists_and_isolates_books(tmp_path, monkeypatch):
    from realknowledgehub_rag.chat import answer
    from realknowledgehub_rag.graph import BookGraph

    first = StatisticalBook.from_evidence(edition("a", 11), "alpha.pdf")
    second = StatisticalBook.from_evidence(edition("b", 34), "beta.pdf")

    async def run():
        books = [first, second, first]
        question = "الصادرات السلعية ٢٠٢٤"
        _, _, rows, hits = await answer(books, question, [], False, tmp_path)
        assert hits["graph"]["books"] == 2
        (link,) = hits["graph"]["related"]
        assert link["relation"] == "same_indicator"
        assert link["cell"]["year"] == 2024 and link["cell"]["source_page"] == 34
        assert link["book"]["file"] == "beta.pdf"
        assert {s["page"] for s in hits["sources"]} == {11, 34}
        assert {r[-2] for r in rows} == {"alpha.pdf", "beta.pdf"}
        assert all(file in hits["answer"] for file in ("alpha.pdf", "beta.pdf"))
        files = list(tmp_path.glob("stats_graph_*/graph_*.graphml"))
        assert len(files) == 1 and b"indicator:" in files[0].read_bytes()
        isolated = await retrieve(first, tmp_path, question)
        assert not isolated["graph"]["related"] and "beta.pdf" not in isolated["answer"]

        def unexpected(*a):
            pytest.fail("Reloading the same graph should not re-import it")

        monkeypatch.setattr(BookGraph, "_project", unexpected)
        again = await retrieve([second, first], tmp_path, question)
        assert again["graph"]["related"][0]["book"]["file"] == "alpha.pdf"
        off = await retrieve(books, tmp_path, question, graph=False)
        assert "graph" not in off and "beta.pdf" not in off["answer"]

    asyncio.run(run())


def test_graph_conflicting_editions_never_trigger_generation(tmp_path, monkeypatch):
    from realknowledgehub_rag import answers

    a, b = edition("c", 11), edition("d", 34)
    changed = next(f for f in b["table_facts"] if f["value"] == "25,054")
    changed.update(
        value="24,000", numeric_value="24000", normalized_value="24000000000"
    )
    books = [
        StatisticalBook.from_evidence(data, name)
        for data, name in [(a, "a.pdf"), (b, "b.pdf")]
    ]

    def unexpected(*a):
        pytest.fail("Conflicting sources must not be sent for drafting")

    monkeypatch.setattr(answers, "_draft", unexpected)
    hits = asyncio.run(retrieve(books, tmp_path, "Merchandise Exports 2024", llm=True))
    assert hits["answer_status"] == "conflict"
    assert hits["graph"]["conflicts"] == 1
    assert all(x in hits["answer"] for x in ("25,054", "24,000", "a.pdf", "b.pdf"))


def test_graph_filters_units_reviewed_cells_and_wrong_year(tmp_path):
    a, b, c = edition("e", 1), edition("f", 2), edition("g", 3)
    for f in b["table_facts"]:
        f["currency"] = "USD"
    held = next(f for f in c["table_facts"] if f["value"] == "25,054")
    held["requires_review"] = True
    books = [
        StatisticalBook.from_evidence(d, str(i) + ".pdf")
        for i, d in enumerate([a, b, c])
    ]
    hits = asyncio.run(retrieve(books, tmp_path, "Merchandise Exports 2024"))
    assert hits["graph"]["related"] == []
    data = next(tmp_path.glob("stats_graph_*/graph_*.graphml")).read_text(
        encoding="utf-8"
    )
    assert held["id"] not in data


def test_graph_traverses_verified_components_across_books(tmp_path):
    def make(doc_id, rows):
        table = Table(
            1, "t", None, "", [["Item", "2024", "2023"], *rows], 1, [], "t.csv"
        )
        doc = ParseResult(
            [
                Page(
                    0,
                    "",
                    "extracted",
                    [Block(1, "unit", None, "Mn. R.O", role="unit"), table],
                )
            ],
            document_id=doc_id * 64,
        )
        return StatisticalBook.from_evidence(doc.pre_ingest(), doc_id + ".pdf")

    first = make("h", [["Revenue", "30", "15"], ["Costs", "7", "3"]])
    other = make(
        "i", [["North", "10", "5"], ["South", "20", "10"], ["Revenue", "30", "15"]]
    )
    # Model an exported calculation whose child rows appear only in the second book.
    parent, child = [
        next(f for f in other.released_facts if f["value"] == v) for v in ("30", "10")
    ]
    other.knowledge_graph["edges"].append(
        dict(
            source=parent["id"],
            type="has_component",
            target=child["id"],
            rule="column_total",
            status="exact",
        )
    )

    async def run():
        hits = await retrieve([first, other], tmp_path, "Revenue 2024")
        children = [e for e in hits["graph"]["related"] if e["relation"] == "component"]
        assert (
            children[0]["via"] == parent["id"]
            and children[0]["cell"]["source_id"] == child["id"]
        )
        reverse = await retrieve([first, other], tmp_path, "North 2024")
        assert reverse["doc_id"] == other.doc_id
        assert any(e["relation"] == "total" for e in reverse["graph"]["related"])

    asyncio.run(run())


@pytest.fixture
def indicator_requests(monkeypatch):
    import numpy as np

    from realknowledgehub_rag import embeddings

    calls = []

    async def embed(labels):
        calls.append(labels)
        values = np.zeros((len(labels), embeddings.DIMENSIONS), dtype=np.float32)
        for row, label in enumerate(labels):
            values[row, :2] = (
                (0.8, 0.6) if label in {"goods exports", "صادرات السلع"} else (1, 0)
            )
        return values

    monkeypatch.setattr(embeddings, "openai_embeddings", lambda: embed)
    return calls


def renamed_edition(letter, page, *, value="25,054", currency="OMR"):
    data = edition(letter, page)
    for fact in data["table_facts"]:
        if fact.get("subject_en") != "Merchandise Exports":
            continue
        fact.update(
            subject_ar="صادرات السلع", subject_en="Goods Exports", currency=currency
        )
        if fact.get("year") == 2024:
            fact.update(value=value, numeric_value=value.replace(",", ""))
    return StatisticalBook.from_evidence(data, letter + ".pdf")


def test_semantic_indicator_links_are_optional_scoped_and_cached(
    tmp_path, indicator_requests
):
    from realknowledgehub_rag.chat import answer

    first = StatisticalBook.from_evidence(edition("a", 11), "a.pdf")
    second = renamed_edition("b", 34)
    question = "الصادرات السلعية ٢٠٢٤"

    async def run():
        books = [first, second]
        plain = await retrieve(books, tmp_path, question)
        assert plain["graph"]["related"] == []
        assert not indicator_requests
        _, _, rows, hits = await answer(
            books, question, [], False, tmp_path, semantic_links=True
        )
        (link,) = hits["graph"]["related"]
        assert link["relation"] == "semantic_indicator"
        assert link["similarity"] == pytest.approx(0.8)
        assert "0.800" in hits["answer"] and "0.800" in rows[-1][-1]
        assert link["cell"]["year"] == 2024
        assert {s["page"] for s in hits["sources"]} == {11, 34}
        assert indicator_requests == [
            sorted(
                [
                    "goods exports",
                    "merchandise exports",
                    "الصادرات السلعية",
                    "صادرات السلع",
                ]
            )
        ]
        warm = await retrieve(books, tmp_path, question, semantic_links=True)
        assert warm["graph"] == hits["graph"]
        # New graph revision, same labels. A changed number blocks drafting.
        changed = await retrieve(
            [first, renamed_edition("c", 44, value="24,900")],
            tmp_path,
            question,
            semantic_links=True,
        )
        assert changed["answer_status"] == "conflict"
        assert changed["graph"]["related"][0]["conflict"]
        assert "24,900" in changed["answer"]
        assert len(indicator_requests) == 1
        assert (await retrieve(books, tmp_path, question))["graph"]["related"] == []

    asyncio.run(run())


def test_incompatible_groups_never_send_labels(tmp_path, indicator_requests):
    from realknowledgehub_rag.matching import IndicatorMatcher

    matcher = IndicatorMatcher()
    matcher.add("omr", "a", ("", "merchandise exports"), "a1")
    matcher.add("omr", "b", ("", "merchandise imports"), "b1")
    matcher.add("omr", "b", ("", "non oil exports"), "b2")
    matcher.add("usd", "b", ("", "goods exports"), "b3")
    matcher.add("omr", "a", ("", "goods exports"), "a2")

    async def run():
        assert [m async for m in matcher.matches(tmp_path)] == []
        first = StatisticalBook.from_evidence(edition("a", 11), "a.pdf")
        second = renamed_edition("b", 34, currency="USD")
        result = await retrieve(
            [first, second], tmp_path, "Merchandise Exports 2024", semantic_links=True
        )
        assert result["graph"]["related"] == []

    asyncio.run(run())
    assert not indicator_requests


def test_semantic_match_requires_unambiguous_reciprocal_nearest():
    import numpy as np

    from realknowledgehub_rag.matching import _nearest

    x = np.array([[1.0, 0.0]])
    assert list(_nearest(x, np.array([[0.7, 0.714]]))) == []
    assert list(_nearest(x, np.array([[0.82, 0.572], [0.8, 0.6]]))) == []
    assert dict(_nearest(x, np.array([[1.0, 0.0], [0.8, 0.6]])))[0][0] == 0


def annual_book(letter, page, ar, en, values):
    rows = [
        ["Item", *map(str, values), "البيان"],
        [en, *map(str, values.values()), ar],
        ["Imports", *["75" for _ in values], "الواردات"],
    ]
    doc = ParseResult(
        [
            Page(
                0,
                "",
                "extracted",
                [
                    Block(1, "units", None, "مليون ر.ع\nMn. R.O", role="unit"),
                    Table(1, "demo", None, "", rows, 1, [], "t.csv"),
                ],
            )
        ],
        document_id=letter * 64,
        page_sources=((page, 0, 200),),
    )
    return doc.pre_ingest()


def review_pair(overlap=120):
    first = annual_book(
        "a", 11, "الصادرات السلعية", "Merchandise Exports", {2022: 100, 2023: 120}
    )
    second = annual_book(
        "b", 34, "صادرات السلع", "Goods Exports", {2023: overlap, 2024: 150}
    )
    return [
        StatisticalBook.from_evidence(first, "one.pdf"),
        StatisticalBook.from_evidence(second, "two.pdf"),
    ]


def test_review_across_books_is_persistent_reversible_and_scoped(
    tmp_path, indicator_requests
):
    from realknowledgehub_rag.chat import answer
    from realknowledgehub_rag.retrieval import review_links
    from realknowledgehub_rag.reviews import LinkReviews

    async def run():
        books = review_pair()
        q = "نمو الصادرات السلعية من 2022 إلى 2024"
        proposals = await review_links(books, tmp_path, discover=True)
        (proposal,) = proposals.values()
        assert proposal["status"] == "pending"
        assert not (await retrieve(books, tmp_path, q))["analysis"].get("rows")
        store = LinkReviews(tmp_path, books)
        store.decide(proposal["id"], "approved", 0)
        with pytest.raises(ValueError):
            store.decide(proposal["id"], "rejected", 0)
        reopened = review_pair()[::-1]
        (link,) = (await review_links(reopened, tmp_path)).values()
        assert link["status"] == "approved" and link["updated"]
        history, _, rows, hits = await answer(reopened, q, [], False, tmp_path)
        assert hits["analysis"]["percent_change"] == "50.000000"
        gulf = await retrieve(
            reopened, tmp_path, "بغيت أعرف كم زادت الصادرات السلعية من ٢٠٢٢ لين ٢٠٢٤؟"
        )
        assert gulf["analysis"] == hits["analysis"]
        assert gulf["sources"] == hits["sources"]
        assert hits["analysis"]["difference"] == "50"
        assert [r[-2] for r in rows] == ["one.pdf", "two.pdf"]
        assert "50%" in history[-1]["content"]
        assert {s["page"] for s in hits["sources"]} == {11, 34}
        assert hits["analysis"]["review_ids"] == [link["id"]]
        total = await retrieve(books, tmp_path, "sum merchandise exports 2022 to 2024")
        assert total["analysis"]["sum"] == "370"
        assert (
            len(total["analysis"]["rows"]) == 3
            and len(total["analysis"]["evidence"]) == 4
        )
        assert (await retrieve(books, tmp_path, "average goods exports 2022 to 2024"))[
            "analysis"
        ]["average"] == "123.333333"
        ranking = await retrieve(books, tmp_path, "رتب الصادرات السلعية")
        assert [r["year"] for r in ranking["analysis"]["rows"]] == [2024, 2023, 2022]
        assert not (await retrieve(books, tmp_path, q, graph=False))["analysis"].get(
            "rows"
        )
        assert not (
            await retrieve(books, tmp_path, "sum merchandise exports 2021 to 2024")
        )["analysis"].get("rows")
        assert not await review_links(review_pair(122), tmp_path)
        assert len(indicator_requests) == 1
        store.decide(link["id"], "rejected", 1)
        rejected = await retrieve(
            books, tmp_path, "Merchandise Exports 2023", semantic_links=True
        )
        assert not rejected["graph"]["related"]
        assert not (await retrieve(books, tmp_path, q))["analysis"].get("rows")
        store.decide(link["id"], "pending", 2)
        assert (await review_links(books, tmp_path))[link["id"]]["status"] == "pending"

    asyncio.run(run())


def test_approval_does_not_resolve_conflicting_years(
    tmp_path, indicator_requests, monkeypatch
):
    from realknowledgehub_rag import answers
    from realknowledgehub_rag.retrieval import review_links
    from realknowledgehub_rag.reviews import LinkReviews

    def unexpected(*args):
        pytest.fail("A conflicting year must block drafting")

    monkeypatch.setattr(answers, "_draft", unexpected)

    async def run():
        books = review_pair(125)
        (link,) = (await review_links(books, tmp_path, discover=True)).values()
        LinkReviews(tmp_path, books).decide(link["id"], "approved", link["version"])
        hits = await retrieve(
            books, tmp_path, "sum merchandise exports 2022 to 2024", llm=True
        )
        assert hits["answer_status"] == "conflict" and "sum" not in hits["analysis"]
        assert all(s in hits["answer"] for s in ("120", "125", "one.pdf", "two.pdf"))

    asyncio.run(run())


def test_file_usage_stays_out_of_index_identity(tmp_path):
    doc = report()
    usage = {"processed_pages": 1, "elapsed_ms": 2.1, "vlm": {"calls": 0}}
    measured = replace(doc, usage=usage)
    book = StatisticalBook.from_evidence(measured.pre_ingest(), "a.pdf")
    assert (
        book.doc_id == StatisticalBook.from_evidence(doc.pre_ingest(), "a.pdf").doc_id
    )
    hits = asyncio.run(
        retrieve(book, tmp_path, "Merchandise Exports 2024", graph=False)
    )
    assert hits["file_usage"][0]["usage"]["vlm"]["calls"] == 0
    counts = hits["file_usage"][0]["usage"]["pre_ingestion"]
    assert counts["facts"] == 4 and counts["table_facts"] == 8
    assert "elapsed_ms" not in book.usage


@pytest.mark.parametrize(
    "phrase",
    [
        "شكثر كانت الصادرات السلعية في ٢٠٢٤؟",
        "بكم كانت الصادرات السلعية سنة ٢٠٢٤؟",
        "جم كانت الصادرات السلعيه سنه ٢٠٢٤؟",
        "أبا أعرف كم وصلت الصادرات السلعية عام 2024",
        "لو سمحت عطني صادرات سلعية ٢٠٢٤",
        "أبغي أعرف كم الصادرات السلعية بالريال العماني ٢٠٢٤",
        "بغيت أعرف شكثر Merchandise Exports في ٢٠٢٤",
    ],
)
def test_gulf_lookup_uses_exact_arabic_evidence(tmp_path, phrase):
    book = StatisticalBook.from_evidence(report().pre_ingest(), "trade.pdf")
    hits = asyncio.run(
        retrieve(book, tmp_path, phrase, embedding="openai", graph=False)
    )
    assert hits["embedding"] is None and hits["matching_cells"] == 1
    assert hits["query"]["original"] == phrase
    assert hits["query"]["intent"] == "lookup"
    assert hits["facts"][0]["value"] == "25,054"
    assert all(
        word in hits["answer"]
        for word in ("الصادرات السلعية", "مبدئية", "المصدر", "ص 176")
    )
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "question, op, field, value",
    [
        (
            "وش كثر زادت الصادرات السلعية من ٢٠٢٣ إلى ٢٠٢٤؟",
            "growth",
            "difference",
            "2158",
        ),
        (
            "أبي أعرف كم زادت الصادرات السلعية من 2023 لين 2024؟",
            "growth",
            "percent_change",
            "9.425227",
        ),
        ("شكثر ارتفعت Merchandise Exports في ٢٠٢٤", "growth", "difference", "2158"),
        (
            "شكثر زادت الصادرات السلعية بالميه في ٢٠٢٤",
            "growth",
            "percent_change",
            "9.425227",
        ),
        (
            "بغيت أعرف كم انخفضت الصادرات السلعية في ٢٠٢٤",
            "growth",
            "difference",
            "2158",
        ),
        (
            "شنو الفرق بين الواردات السلعية في ٢٠٢٣ و٢٠٢٤؟",
            "compare",
            "difference",
            "1786",
        ),
        ("كم يطلع مجموع الواردات السلعية من ٢٠٢٣ لين ٢٠٢٤؟", "sum", "sum", "31916"),
        (
            "عطني متوسط الواردات السلعية من ٢٠٢٣ لين ٢٠٢٤",
            "average",
            "average",
            "15958.000000",
        ),
    ],
)
def test_gulf_calculation_uses_observed_sign_and_period(question, op, field, value):
    book = StatisticalBook.from_evidence(report().pre_ingest(), "trade.pdf")
    a = calculate(book, question)
    assert a["operation"] == op and a[field] == value
    assert [row["year"] for row in a["rows"]] == [2023, 2024]


def test_rank_spellings_and_inclusive_range():
    book = StatisticalBook.from_evidence(
        annual_book(
            "g",
            12,
            "الصادرات السلعية",
            "Merchandise Exports",
            {2022: 140, 2023: 100, 2024: 110},
        ),
        "gulf.pdf",
    )
    for q, year in [
        ("وش أعلى سنة للصادرات السلعية؟", 2022),
        ("ويش أقل سنه للصادرات السلعيه", 2023),
        ("شو السنة اللي كانت فيها الصادرات السلعية أعلى شي؟", 2022),
        ("شنو اوطى سنة حق الصادرات السلعية؟", 2023),
    ]:
        assert calculate(book, q)["rows"][0]["year"] == year
    assert (
        calculate(book, "عطني مجموع الصادرات السلعية من ٢٠٢٢ لين ٢٠٢٤")["sum"] == "350"
    )
    assert calculate(book, "عطني مجموع الصادرات السلعية ٢٠٢٢ و٢٠٢٤")["sum"] == "250"


def test_gulf_clarifies_incomplete_or_ambiguous_prompts_without_cloud(tmp_path):
    book = StatisticalBook.from_evidence(report().pre_ingest(), "trade.pdf")
    for text, reason in [
        ("وش الفرق بينهم؟", "missing_subject"),
        ("كم يطلع مجموعهم؟", "missing_subject"),
        ("ما أعلى أو أقل سنة للصادرات السلعية؟", "ambiguous"),
        ("عطني متوسط الواردات السلعية", "specify_years"),
    ]:
        hits = asyncio.run(retrieve(book, tmp_path, text, embedding="openai", llm=True))
        assert hits["analysis"]["reason"] == reason
        assert hits["answer_status"] == "insufficient"
        assert not hits["facts"] and not hits["sources"] and not hits["suggestions"]
    assert not list(tmp_path.iterdir())


def test_gulf_numeric_guards_and_english_wording(tmp_path):
    from realknowledgehub_rag.answers import _render
    from realknowledgehub_rag.language import normalize_question

    book = StatisticalBook.from_evidence(report().pre_ingest(), "trade.pdf")
    assert "35 جم" in normalize_question("وزن العبوة ٣٥ جم")
    assert "-1,200.5%" in normalize_question("كم تغيرت -١٬٢٠٠٫٥٪")
    for q in (
        "شكثر الصادرات السلعية عام ٢٠٢٤ بالدولار الكندي؟",
        "جم الصادرات السلعية ٢٠٢٣ ٢٥٠٥٤؟",
    ):
        hits = asyncio.run(retrieve(book, tmp_path, q, graph=False))
        assert not hits["facts"] and not hits["suggestions"]
    assert "rows" not in calculate(
        book, "بغيت نمو الصادرات السلعية بالدينار الكويتي 2024"
    )
    with pytest.raises(ValueError, match="Arabic"):
        _render(dict(supported=True, before_value="was", value="25"), {"value": "25"})


def test_wrong_gulf_premise_does_not_change_observed_direction(tmp_path):
    book = StatisticalBook.from_evidence(report().pre_ingest(), "trade.pdf")
    hits = asyncio.run(
        retrieve(book, tmp_path, "شكثر نزلت الصادرات السلعية من ٢٠٢٣ لين ٢٠٢٤؟")
    )
    assert "ارتفعت القيمة" in hits["answer"]
    assert "9.43%" in hits["answer"] and "ص 176" in hits["answer"]


def test_dialect_embeddings_deduplicate_and_reuse_across_books():
    from unittest.mock import AsyncMock, Mock

    from realknowledgehub_rag.embeddings import MODEL
    from realknowledgehub_rag.query import interpret
    from realknowledgehub_rag.retrieval import _QueryVectors

    async def run():
        raw = "عطني مبيعات الخارج ٢٠٢٤"
        variants = _QueryVectors(interpret(raw))
        embed = AsyncMock(return_value=[[1, 0], [0, 1]])
        embed.model_name = MODEL
        for _ in range(2):
            rag = Mock(embedding_func=embed)
            rag.chunks_vdb.query = AsyncMock(
                side_effect=[
                    [
                        {"id": "same", "distance": 0.6},
                        {"id": "original", "distance": 0.5},
                    ],
                    [
                        {"id": "same", "distance": 0.9},
                        {"id": "normalized", "distance": 0.7},
                    ],
                ]
            )
            results = await variants.candidates(rag, 5)
            assert [(r["id"], r["distance"]) for r in results] == [
                ("same", 0.9),
                ("normalized", 0.7),
                ("original", 0.5),
            ]
        embed.assert_awaited_once_with([raw, "مبيعات الخارج 2024"], context="query")

    asyncio.run(run())


def test_gulf_chat_followup_uses_fresh_verified_evidence(tmp_path, monkeypatch):
    from realknowledgehub_rag import answers, chat

    book = StatisticalBook.from_evidence(report().pre_ingest(), "trade.pdf")
    sent = []

    async def draft(question, fields, operation, model):
        sent.append(question)
        raise ValueError("use local fallback")

    monkeypatch.setattr(answers, "_draft", draft)

    async def run():
        history, _, _, first = await chat.answer(
            book, "شكثر كانت الصادرات في ٢٠٢٤؟", [], True, tmp_path
        )
        assert first["matching_cells"] == 1 and first["facts"][0]["value"] == "25,054"
        history[-1]["content"] = "قيمة غير موثقة 99999"
        history, _, rows, second = await chat.answer(
            book, "و٢٠٢٣؟", history, True, tmp_path, llm=True
        )
        assert history[-2]["content"] == second["query"]["original"] == "و٢٠٢٣؟"
        assert sent == [second["query"]["resolved"]] == ["الصادرات السلعية 2023"]
        assert second["embedding"] is None and second["matching_cells"] == 1
        assert (
            second["facts"][0]["source_id"] == first["facts"][0]["previous_year"]["id"]
        )
        assert rows[0][2] == "22,896" and "ص 176" in second["answer"]
        history, _, _, comparison = await chat.answer(
            book, "وش الفرق بينهم؟", history, True, tmp_path
        )
        assert comparison["analysis"]["difference"] == "2158"
        assert "9.43%" in comparison["answer"]
        (source,) = comparison["sources"]
        assert source["page"] == 176
        assert set(source["cell_ids"]) == {
            first["facts"][0]["source_id"],
            second["facts"][0]["source_id"],
        }
        _, _, _, cleared = await chat.answer(book, "و٢٠٢٣؟", [], True, tmp_path)
        assert cleared["analysis"]["reason"] == "missing_subject"

    asyncio.run(run())


@pytest.mark.parametrize(
    "followup",
    [
        "و 2023؟",
        "طيب وكم كانت سنة ٢٠٢٣؟",
        "والسنة اللي قبلها؟",
        "ماذا عن ٢٠٢٣؟",
        "نفس المؤشر في ٢٠٢٣",
    ],
)
def test_annual_followup_preserves_series_and_switches_indicator(tmp_path, followup):
    from realknowledgehub_rag.conversation import Conversation

    book = StatisticalBook.from_evidence(report().pre_ingest(), "trade.pdf")
    session = Conversation()

    def ask(text):
        return asyncio.run(
            retrieve(
                book,
                tmp_path,
                text,
                conversation=session,
                graph=False,
                embedding="openai",
            )
        )

    ask("الصادرات ٢٠٢٤")
    assert ask(followup)["facts"][0]["value"] == "22,896"
    assert ask("والواردات؟")["facts"][0]["value"] == "15,065"
    assert ask("والسنة اللي بعدها؟")["facts"][0]["value"] == "16,851"
    assert not list(tmp_path.iterdir())


def test_scoped_followup_does_not_leak_between_sessions_or_books(tmp_path):
    from realknowledgehub_rag.conversation import Conversation

    a = StatisticalBook.from_evidence(edition("a", 176), "a.pdf")
    b = StatisticalBook.from_evidence(edition("b", 7), "b.pdf")
    session = Conversation()

    def ask(question, book=a, context=session):
        return asyncio.run(
            retrieve(
                book,
                tmp_path,
                question,
                conversation=context,
                graph=False,
                embedding="openai",
            )
        )

    ask("الصادرات 2024")
    for other in (None, Conversation()):
        assert ask("و٢٠٢٣؟", context=other)["analysis"]["reason"] == "missing_subject"
    missing = ask("و١٩٩٩؟")
    assert missing["analysis"]["reason"] == "missing_period"
    assert not missing["facts"] and not missing["sources"]
    assert ask("و٢٠٢٣؟")["facts"][0]["value"] == "22,896"
    assert ask("و٢٠٢٤؟", b)["analysis"]["reason"] == "missing_subject"
    assert session.focus is None
    ask("الصادرات 2023")
    session.clear()
    assert ask("و٢٠٢٤؟")["analysis"]["reason"] == "missing_subject"
    assert not list(tmp_path.iterdir())


def test_ambiguous_lookup_never_inherits_the_first_hit(tmp_path):
    from realknowledgehub_rag.conversation import Conversation

    session = Conversation()
    book = StatisticalBook.from_evidence(report().pre_ingest(), "trade.pdf")

    def ask(text):
        return asyncio.run(
            retrieve(book, tmp_path, text, limit=1, conversation=session, graph=False)
        )

    ask("الواردات 2024")
    assert ask("Merchandise 2024")["matching_cells"] == 2
    assert ask("و٢٠٢٣؟")["analysis"]["reason"] == "missing_subject"


def test_interactive_context_and_clear(tmp_path, monkeypatch, capsys):
    questions = iter(["شكثر كانت الصادرات في ٢٠٢٤؟", "و٢٠٢٣؟", ":clear", "و٢٠٢٣؟", ""])
    monkeypatch.setattr("builtins.input", lambda _: next(questions))
    book = StatisticalBook.from_evidence(report().pre_ingest(), "trade.pdf")
    asyncio.run(retrieve(book, tmp_path, "", interactive=True, graph=False))
    before, after = capsys.readouterr().out.split("تم مسح سياق المحادثة.")
    assert "22,896 مليون ريال عماني عام 2023" in before
    assert "أي مؤشر تقصد" in after and "22,896" not in after


def test_followup_stays_with_verified_edition_even_if_another_has_the_year(tmp_path):
    from realknowledgehub_rag.conversation import Conversation

    def trade(letter, page, years):
        return StatisticalBook.from_evidence(
            annual_book(letter, page, "الصادرات السلعية", "Merchandise Exports", years),
            letter + ".pdf",
        )

    older = trade("a", 11, {2021: 100, 2022: 120})
    current = trade("b", 34, {2023: 130, 2024: 150})
    session = Conversation()

    async def ask(text):
        return await retrieve(
            [older, current], tmp_path, text, conversation=session, embedding="openai"
        )

    async def run():
        assert (await ask("الصادرات ٢٠٢٤"))["doc_id"] == current.doc_id
        missing = await ask("و٢٠٢٢؟")
        assert missing["analysis"]["reason"] == "missing_period"
        assert missing["embedding"] is None and not missing["sources"]
        followup = await ask("و٢٠٢٣؟")
        assert followup["facts"][0]["value"] == "130"
        assert followup["sources"][0]["page"] == 34
        assert (await ask("الصادرات ٢٠٢٢"))["doc_id"] == older.doc_id

    asyncio.run(run())


def followups(book, tmp_path, *, graph=False):
    """Ask through the public API without a vector index or an API key."""
    from realknowledgehub_rag.conversation import Conversation

    session = Conversation()

    def ask(text, **options):
        return asyncio.run(
            retrieve(book, tmp_path, text, graph=graph, conversation=session, **options)
        )

    return ask


def test_pair_switches_between_indicator_and_year(tmp_path):
    book = StatisticalBook.from_evidence(report().pre_ingest(), "trade.pdf")
    ask = followups(book, tmp_path)
    exports = ask("شكثر كانت الصادرات في ٢٠٢٤؟")
    imports = ask("والواردات؟")
    result = ask("شو الفرق بينهم؟")
    comparison = result["analysis"]
    assert comparison["axis"] == result["query"]["axis"] == "indicator"
    assert comparison["difference"] == "8203" and "percent_change" not in comparison
    assert "8,203" in result["answer"] and "نمو" not in result["answer"]
    assert result["sources"][0]["cell_ids"] == [
        h["facts"][0]["source_id"] for h in (exports, imports)
    ]
    assert all(r["year"] == 2024 for r in comparison["rows"])
    assert ask("قارنهم")["analysis"]["difference"] == "8203"
    assert ask("و٢٠٢٣؟")["facts"][0]["value"] == "15,065"
    change = ask("وش الفرق بينهم؟")["analysis"]
    assert change["axis"] == "year" and change["difference"] == "1786"
    assert not list(tmp_path.iterdir())


def test_pair_reverse_order_and_explicit_indicators(tmp_path):
    book = StatisticalBook.from_evidence(report().pre_ingest(), "trade.pdf")
    ask = followups(book, tmp_path)
    ask("الواردات ٢٠٢٤")
    ask("الصادرات ٢٠٢٤")
    result = ask("كم الفرق؟")
    assert result["analysis"]["difference"] == "-8203"
    assert result["query"]["original"] == "كم الفرق؟"
    assert "الواردات" in result["query"]["resolved"]
    assert "الصادرات" in result["query"]["resolved"]


def country_book():
    sample = report()
    sample.pages[0].blocks[1].cells[:] = [
        ["Country", "2024", "2023", "الدولة"],
        ["Saudi Arabia", "100", "90", "السعودية"],
        ["UAE", "80", "75", "الإمارات"],
        ["Qatar", "65", "63", "قطر"],
    ]
    return StatisticalBook.from_evidence(sample.pre_ingest(), "gcc.pdf")


def test_country_followup_keeps_year_and_replaces_oldest_country(tmp_path):
    book = country_book()
    ask = followups(book, tmp_path)
    ask("كم كانت السعودية في ٢٠٢٤؟")
    assert ask("والإمارات؟")["facts"][0]["value"] == "80"
    h = ask("قارنهم")
    assert h["analysis"]["axis"] == "country" and h["analysis"]["difference"] == "20"
    assert "السعودية" in h["answer"] and "الإمارات" in h["answer"]
    assert ask("وقطر؟")["facts"][0]["value"] == "65"
    assert ask("شو الفرق بينهم؟")["analysis"]["difference"] == "15"
    assert ask("و٢٠٢٣؟")["facts"][0]["value"] == "63"
    assert ask("والفرق؟")["analysis"]["axis"] == "year"


def test_followup_cannot_mix_dimensions_or_guess_an_unseen_country(tmp_path):
    ask = followups(country_book(), tmp_path)
    ask("السعودية ٢٠٢٤")
    missing = ask("والكويت؟")
    assert missing["analysis"]["reason"] == "missing_period" and not missing["sources"]
    ask("وقطر ٢٠٢٣؟")
    result = ask("وش الفرق بينهم؟", llm=True)
    assert result["analysis"]["reason"] == "multiple_dimensions"
    assert not result["sources"] and result["answer_status"] == "insufficient"
    ask = followups(
        StatisticalBook.from_evidence(report().pre_ingest(), "trade.pdf"), tmp_path
    )
    ask("الصادرات ٢٠٢٤")
    assert ask("وش الفرق بينهم؟")["analysis"]["reason"] == "missing_pair"
    ask("الصادرات ٢٠٢٤")
    ask("الواردات ٢٠٢٣")
    assert ask("قارنهم")["analysis"]["reason"] == "multiple_dimensions"


@pytest.mark.parametrize(
    "change",
    [{"currency": "USD"}, {"scale": 1000}, {"unit_kind": "percent", "unit": "%"}],
)
def test_incompatible_indicator_cells_never_authorize_arithmetic(tmp_path, change):
    data = report().pre_ingest().to_dict()
    for cell in data["table_facts"]:
        if cell.get("subject_en") == "Merchandise Imports":
            cell.update(change)
    ask = followups(StatisticalBook.from_evidence(data, "mixed.pdf"), tmp_path)
    ask("الصادرات ٢٠٢٤")
    ask("والواردات؟")
    blocked = ask("قارنهم", llm=True)
    assert blocked["analysis"]["reason"] == "incompatible_units"
    assert not blocked["sources"] and blocked["answer_status"] == "insufficient"
    assert not list(tmp_path.iterdir())


def test_same_year_percentages_use_points_not_growth(tmp_path):
    sample = report()
    sample.pages[0].blocks[0] = replace(sample.pages[0].blocks[0], text="%")
    sample.pages[0].blocks[1].cells[1][1:3] = ["37%", "30%"]
    sample.pages[0].blocks[1].cells[2][1:3] = ["25%", "23%"]
    ask = followups(
        StatisticalBook.from_evidence(sample.pre_ingest(), "rates.pdf"), tmp_path
    )
    ask("الصادرات ٢٠٢٤")
    ask("والواردات؟")
    h = ask("وش الفرق بينهم؟")
    assert h["analysis"]["percentage_points"] == "12"
    assert "12 نقطة مئوية" in h["answer"] and "نمو" not in h["answer"]


def cross_book():
    sample = report()
    sample.pages[0].blocks[1] = replace(
        sample.pages[0].blocks[1],
        cells=[
            ["Item", "2024", "2024", "البيان"],
            ["Item", "السعودية", "الإمارات", "البيان"],
            ["Exports", "100", "85", "الصادرات"],
            ["Imports", "55", "61", "الواردات"],
        ],
        header_row_count=2,
    )
    return StatisticalBook.from_evidence(sample.pre_ingest(), "gcc.pdf")


def test_country_columns_preserve_indicator_and_switch_only_one_dimension(tmp_path):
    ask = followups(cross_book(), tmp_path)
    assert ask("الصادرات السعودية ٢٠٢٤")["facts"][0]["value"] == "100"
    assert ask("والإمارات؟")["facts"][0]["value"] == "85"
    result = ask("وش الفرق بينهم؟")
    assert result["analysis"]["axis"] == "country"
    assert result["analysis"]["difference"] == "15"
    assert "السعودية" in result["answer"] and "الإمارات" in result["answer"]
    assert ask("والواردات؟")["facts"][0]["value"] == "61"
    assert ask("قارنهم")["analysis"]["axis"] == "indicator"
    ask("الصادرات السعودية ٢٠٢٤")
    assert ask("قارنهم")["analysis"]["reason"] == "multiple_dimensions"


@pytest.mark.parametrize(
    ("prompt", "axis", "difference"),
    [
        ("شو الفرق بين الصادرات والواردات في ٢٠٢٤؟", "indicator", "8203"),
        (
            "قارن بين الواردات السلعية و الصادرات السلعية لسنة 2024",
            "indicator",
            "-8203",
        ),
        ("الصادرات مقابل الواردات 2023", "indicator", "7831"),
        ("قارن الصادرات مع الواردات عام ٢٠٢٤", "indicator", "8203"),
        (
            "Compare merchandise exports and merchandise imports in 2024",
            "indicator",
            "8203",
        ),
        ("شو الفرق بين الصادرات في ٢٠٢٣ و٢٠٢٤؟", "year", "2158"),
        ("قارن الصادرات 2024 مقابل 2023", "year", "2158"),
        ("وش الفرق بين ٢٠٢٤ و٢٠٢٣ للصادرات؟", "year", "2158"),
    ],
)
def test_direct_comparison_routes_without_history_or_vectors(
    tmp_path, prompt, axis, difference
):
    book = StatisticalBook.from_evidence(report().pre_ingest(), "trade.pdf")
    hits = asyncio.run(
        retrieve(book, tmp_path, prompt, graph=False, embedding="openai")
    )
    assert hits["analysis"]["axis"] == hits["query"]["axis"] == axis
    assert hits["analysis"]["difference"] == difference
    assert hits["query"]["original"] == prompt
    assert hits["matching_cells"] == 2 and hits["embedding"] is None
    assert len(set(hits["sources"][0]["cell_ids"])) == 2
    assert "ص 176" in hits["answer"] and not list(tmp_path.iterdir())
    assert ("percent_change" in hits["analysis"]) == (axis == "year")


@pytest.mark.parametrize(
    ("prompt", "axis", "value"),
    [
        ("قارن الصادرات بين السعودية والإمارات عام ٢٠٢٤", "country", "15"),
        ("شو الفرق بين الإمارات والسعودية في الصادرات 2024؟", "country", "-15"),
        ("قارن الصادرات والواردات في الإمارات سنة ٢٠٢٤", "indicator", "24"),
        ("قارن الواردات في السعودية والواردات في الإمارات ٢٠٢٤", "country", "-6"),
    ],
)
def test_direct_comparison_binds_only_the_requested_axis(prompt, axis, value):
    result = calculate(cross_book(), prompt)
    assert result["axis"] == axis and result["difference"] == value
    assert [r["year"] for r in result["rows"]] == [2024, 2024]


def test_direct_country_rows_and_followups_share_evidence(tmp_path):
    ask = followups(country_book(), tmp_path)
    first = ask("قارن بين السعودية وقطر في ٢٠٢٤")
    assert first["analysis"]["axis"] == "country"
    assert first["analysis"]["difference"] == "35"
    assert ask("شو الفرق بينهم؟")["sources"] == first["sources"]
    assert ask("و٢٠٢٣؟")["facts"][0]["value"] == "63"


def test_direct_rank_and_contextual_year(tmp_path):
    ask = followups(
        StatisticalBook.from_evidence(report().pre_ingest(), "trade.pdf"), tmp_path
    )
    prompt = "أيهما أعلى، الصادرات أم الواردات؟"
    assert ask(prompt)["analysis"]["reason"] == "pair_year"
    ask("الواردات ٢٠٢٤")
    higher = ask(prompt)
    assert higher["analysis"]["axis"] == "indicator"
    assert "الصادرات السلعية" in higher["answer"] and "25,054" in higher["answer"]
    lower = ask("مين أقل الصادرات ولا الواردات في ٢٠٢٣؟")
    assert "الواردات السلعية" in lower["answer"] and "15,065" in lower["answer"]


@pytest.mark.parametrize(
    ("prompt", "reason"),
    [
        ("قارن الصادرات في السعودية والواردات في الإمارات ٢٠٢٤", "multiple_dimensions"),
        ("كم الفرق بين الصادرات والواردات من 2023 إلى 2024؟", "multiple_dimensions"),
        ("قارن السعودية والإمارات عام 2024", "ambiguous_pair"),
        ("قارن الصادرات والواردات في الكويت عام 2024", "country_scope"),
        ("شو الفرق بين الصادرات والواردات في ٢٠١٠؟", "missing_pair"),
    ],
)
def test_direct_comparison_never_guesses_a_pair(tmp_path, prompt, reason):
    h = asyncio.run(
        retrieve(cross_book(), tmp_path, prompt, llm=True, embedding="openai")
    )
    assert h["analysis"]["reason"] == reason
    assert not h["sources"] and not h["facts"] and not h["suggestions"]
    assert h["answer_status"] == "insufficient" and not list(tmp_path.iterdir())


def test_direct_pair_requires_one_book_and_compatible_units(tmp_path):
    books = [
        StatisticalBook.from_evidence(edition(letter, page), letter + ".pdf")
        for letter, page in [("a", 11), ("b", 45)]
    ]
    question = "شو الفرق بين الصادرات والواردات في ٢٠٢٤؟"
    h = asyncio.run(retrieve(books, tmp_path, question, graph=False))
    assert h["analysis"]["reason"] == "ambiguous_pair"
    assert not h["sources"]
    for f in books[0].annual_cells.values():
        if f.get("subject_en") == "Merchandise Imports":
            f["scale"] = 1000
    assert calculate(books[0], question)["reason"] == "incompatible_units"


def test_annual_comparison_preserves_conjunction_inside_heading():
    book = StatisticalBook.from_evidence(
        annual_book(
            "c", 12, "النقل والتخزين", "Transport and storage", {2023: 100, 2024: 110}
        ),
        "transport.pdf",
    )
    for prompt in (
        "قارن النقل والتخزين بين ٢٠٢٣ و٢٠٢٤",
        "compare transport and storage 2024",
    ):
        result = calculate(book, prompt)
        assert result["axis"] == "year" and result["difference"] == "10"


@pytest.mark.parametrize(
    ("prompt", "field", "value"),
    [
        ("اجمع الصادرات والواردات لعام ٢٠٢٤", "sum", "41905"),
        ("الصادرات + الواردات 2024", "sum", "41905"),
        ("متوسط الصادرات والواردات في 2024", "average", "20952.500000"),
        ("اطرح الواردات من الصادرات ٢٠٢٤", "difference", "8203"),
        ("اطرح الصادرات من الواردات عام 2024", "difference", "-8203"),
        ("الصادرات ناقص الواردات ٢٠٢٤", "difference", "8203"),
        ("الواردات - الصادرات ٢٠٢٤", "difference", "-8203"),
        ("كم نسبة الواردات من الصادرات في ٢٠٢٤؟", "ratio", "67.258721"),
        ("كم تمثل الصادرات من الواردات 2024؟", "ratio", "148.679604"),
        ("كم النسبة المئوية للواردات من الصادرات ٢٠٢٤؟", "ratio", "67.258721"),
        ("كم حصة الواردات من مجموع الصادرات والواردات في ٢٠٢٤؟", "share", "40.212385"),
        ("اقسم الواردات على الصادرات في 2024", "divide", "0.672587"),
        ("الصادرات ÷ الواردات ٢٠٢٤", "divide", "1.486796"),
        ("الصادرات 2023 ناقص الصادرات 2024", "difference", "-2158"),
        ("اطرح صادرات ٢٠٢٣ من صادرات ٢٠٢٤", "difference", "2158"),
        ("كم نسبة الصادرات 2024 من الصادرات 2023؟", "ratio", "109.425227"),
    ],
)
def test_arithmetic_has_ordered_evidence_and_never_opens_index(
    tmp_path, prompt, field, value
):
    book = StatisticalBook.from_evidence(report().pre_ingest(), "trade.pdf")
    hits = asyncio.run(
        retrieve(book, tmp_path, prompt, graph=False, embedding="openai")
    )
    assert hits["analysis"][field] == value
    assert hits["matching_cells"] == 2 and hits["embedding"] is None
    assert hits["sources"][0]["cell_ids"] == [
        row["fact_id"] for row in hits["analysis"]["rows"]
    ]
    assert "ص 176" in hits["answer"] and not list(tmp_path.iterdir())


def test_arithmetic_followups_keep_both_values(tmp_path):
    ask = followups(
        StatisticalBook.from_evidence(report().pre_ingest(), "trade.pdf"), tmp_path
    )
    ask("الصادرات 2024")
    ask("والواردات؟")
    for question, answer in [
        ("اجمعهم", "41,905"),
        ("ومتوسطهم؟", "20,952.5"),
        ("اطرحهم", "8,203"),
        ("اقسمهم", "1.49"),
    ]:
        h = ask(question)
        assert answer in h["answer"]
        assert "25,054" in h["answer"] and "16,851" in h["answer"]
    assert ask("شو نسبتهم؟")["analysis"]["reason"] == "denominator"


def test_arithmetic_countries_and_fractional_average(tmp_path):
    ask = followups(cross_book(), tmp_path)
    assert ask("اجمع الصادرات بين السعودية والإمارات 2024")["analysis"]["sum"] == "185"
    assert ask("كم متوسطهم؟")["analysis"]["average"] == "92.500000"
    ratio = ask("كم نسبة صادرات الإمارات من صادرات السعودية ٢٠٢٤؟")
    assert ratio["analysis"]["ratio"] == "85.000000" and "85%" in ratio["answer"]


def test_growth_sign_flat_year_and_zero_base(tmp_path):
    data = annual_book(
        "a",
        1,
        "الصادرات السلعية",
        "Merchandise Exports",
        {2020: 0, 2021: 200, 2022: 150, 2023: 150, 2024: 180},
    )
    ask = followups(StatisticalBook.from_evidence(data, "series.pdf"), tmp_path)
    for question, delta, pct, direction in [
        ("كم نسبة الارتفاع في الصادرات في 2021؟", "200", None, "غير معرّف"),
        ("كم نسبة الهبوط في الصادرات 2022؟", "-50", "-25.000000", "انخفضت"),
        ("شكثر هبطت الصادرات ٢٠٢٣؟", "0", "0.000000", "لم تتغيّر"),
        ("كم نسبة الانخفاض في الصادرات عام 2024؟", "30", "20.000000", "ارتفعت"),
        (
            "كم ارتفعت أو انخفضت الصادرات من 2021 لين 2024؟",
            "-20",
            "-10.000000",
            "انخفضت",
        ),
    ]:
        result = ask(question)
        assert result["analysis"]["difference"] == delta
        assert result["analysis"]["percent_change"] == pct
        assert direction in result["answer"]


def test_undefined_ratios_and_percentage_addition_never_reach_writer(
    tmp_path, monkeypatch
):
    from realknowledgehub_rag import answers

    def unexpected(*args, **kwargs):
        pytest.fail("Undefined calculation must not be sent for wording")

    monkeypatch.setattr(answers, "_draft", unexpected)
    sample = report()
    sample.pages[0].blocks[1].cells[2][1] = "0"
    ask = followups(
        StatisticalBook.from_evidence(sample.pre_ingest(), "zero.pdf"), tmp_path
    )
    for prompt in [
        "اقسم الصادرات على الواردات 2024",
        "كم نسبة الصادرات من الواردات 2024؟",
    ]:
        result = ask(prompt, llm=True)
        assert result["analysis"]["reason"] == "zero_denominator"
        assert "صفر" in result["answer"] and result["sources"]
    sample = report()
    sample.pages[0].blocks[0] = replace(sample.pages[0].blocks[0], text="%")
    sample.pages[0].blocks[1].cells[1][1:3] = ["37%", "30%"]
    sample.pages[0].blocks[1].cells[2][1:3] = ["25%", "23%"]
    ask = followups(
        StatisticalBook.from_evidence(sample.pre_ingest(), "pct.pdf"), tmp_path
    )
    assert (
        ask("اجمع الصادرات والواردات في ٢٠٢٤", llm=True)["analysis"]["reason"]
        == "non_additive"
    )
    assert "12 نقطة مئوية" in ask("اطرح الواردات من الصادرات في ٢٠٢٤")["answer"]
    assert "7 نقطة مئوية" in ask("نسبة النمو في الصادرات ٢٠٢٤")["answer"]


def test_percent_base_and_year_are_explicit_in_arithmetic(tmp_path):
    from realknowledgehub_rag.answers import number

    ask = followups(
        StatisticalBook.from_evidence(report().pre_ingest(), "trade.pdf"), tmp_path
    )
    assert (
        ask("في ٢٠٢٤ كم نسبة الواردات من الصادرات؟")["analysis"]["ratio"] == "67.258721"
    )
    assert ask("كم إجمالي الصادرات والواردات ٢٠٢٤؟")["analysis"]["sum"] == "41905"
    assert ask("اجمع الصادرات ٢٠٢٣ والصادرات ٢٠٢٤")["analysis"]["sum"] == "47950"
    for text in (
        "كم نسبة الصادرات في ٢٠٢٤؟",
        "شو نسبة الفرق بين الصادرات والواردات ٢٠٢٤؟",
    ):
        h = ask(text, llm=True, embedding="openai")
        assert h["analysis"]["reason"] == "denominator" and not h["sources"]
    assert number("-0.000100") == "-0.0001"
    assert number("-0.00") == "0"


@pytest.mark.parametrize(
    "text",
    [
        "كم مجموع الصادرات والواردات في ٢٠٢٤ وشو الفرق بينهم وكم نسبة كل واحد من المجموع؟",
        "اجمع الصادرات والواردات، واحسب الفرق بينهم، وبعدين حصة كل واحد من المجموع في ٢٠٢٤",
        "كم المجموع والفرق بين الصادرات والواردات 2024 ونسبة كل منهما من الإجمالي؟",
        "كم مجموع الصادرات والواردات ٢٠٢٤ وفرقهم ونسبة مساهمة كل وحدة في الإجمالي؟",
    ],
)
def test_multi_shared_cells_read_once_with_citations(tmp_path, monkeypatch, text):
    from unittest.mock import Mock

    from realknowledgehub_rag import chat, query

    book = StatisticalBook.from_evidence(report().pre_ingest(), "trade.pdf")
    match = Mock(wraps=query.direct_cells)
    project = Mock(wraps=query._project)
    monkeypatch.setattr(query, "direct_cells", match)
    monkeypatch.setattr(query, "_project", project)
    history, _, rows, h = asyncio.run(
        chat.answer(book, text, [], True, tmp_path, graph=False)
    )
    assert history[0]["content"] == h["query"]["original"] == text
    assert h["query"]["operations"] == ["sum", "compare", "shares"]
    total, difference, shares = h["analysis"]["results"]
    assert total["sum"] == "41905" and difference["difference"] == "8203"
    assert "difference" not in total and "sum" not in shares
    assert shares["shares"] == ["59.787615", "40.212385"]
    assert all(r["source_indices"] == [1] for r in (total, difference, shares))
    assert (
        len(h["sources"]) == 1
        and len(h["sources"][0]["cell_ids"]) == len(rows) == h["matching_cells"] == 2
    )
    assert all(
        x in h["answer"]
        for x in (
            "41,905",
            "8,203",
            "الصادرات السلعية 59.79%",
            "الواردات السلعية 40.21%",
            "ص 176",
        )
    )
    assert match.call_count == project.call_count == 1
    assert not list(tmp_path.iterdir())
    json.dumps(h)


def test_multi_annual_series_cache_distinct_periods_and_controlled_writer(
    tmp_path, monkeypatch
):
    from unittest.mock import Mock

    from realknowledgehub_rag import answers

    book = StatisticalBook.from_evidence(report().pre_ingest(), "trade.pdf")
    matches = Mock(wraps=book.search_facts)
    monkeypatch.setattr(book, "search_facts", matches)
    calls = []

    async def draft(question, fields, operation, model):
        calls.append(operation)
        assert "47,950" in fields["result_1"] and "23,975" in fields["result_2"]
        raise ValueError("test deterministic fallback")

    monkeypatch.setattr(answers, "_draft", draft)
    h = asyncio.run(
        retrieve(
            book,
            tmp_path,
            "عطني مجموع ومتوسط الصادرات السلعية 2023 و2024",
            llm=True,
            graph=False,
        )
    )
    assert calls == ["multi"] and matches.call_count == 1
    assert (
        h["answer_status"] == "fallback"
        and "47,950" in h["answer"]
        and "23,975" in h["answer"]
    )
    assert len(h["sources"][0]["cell_ids"]) == 2


def test_multi_followup_and_actual_directions(tmp_path):
    ask = followups(
        StatisticalBook.from_evidence(report().pre_ingest(), "trade.pdf"), tmp_path
    )
    missing = ask("كم المجموع والمتوسط والفرق بينهم؟", llm=True)
    assert missing["answer_status"] == "insufficient" and not missing["sources"]
    ask("الصادرات ٢٠٢٤")
    ask("والواردات؟")
    h = ask("كم المجموع والمتوسط والفرق بينهم؟")
    total, mean, diff = h["analysis"]["results"]
    assert (total["sum"], mean["average"], diff["difference"]) == (
        "41905",
        "20952.500000",
        "8203",
    )
    growth = ask("كم ارتفعت الصادرات وكم انخفضت الواردات؟")
    assert growth["matching_cells"] == 4
    assert growth["answer"].count("ارتفعت القيمة") == 2
    assert "9.43%" in growth["answer"] and "11.86%" in growth["answer"]
    assert ask("و٢٠٢٣؟")["analysis"]["reason"] == "missing_subject"


def test_multi_last_three_calendar_years_and_gaps(tmp_path):
    text = "احسب مجموع الصادرات لآخر ثلاث سنوات ونسبة نموها"

    def annual(values):
        return StatisticalBook.from_evidence(
            annual_book("g", 8, "الصادرات السلعية", "Merchandise Exports", values),
            "three.pdf",
        )

    h = asyncio.run(
        retrieve(
            annual({2021: 90, 2022: 100, 2023: 120, 2024: 150}),
            tmp_path,
            text,
            graph=False,
        )
    )
    total, growth = h["analysis"]["results"]
    assert total["sum"] == "370" and growth["percent_change"] == "50.000000"
    assert [r["year"] for r in h["analysis"]["rows"]] == [2022, 2023, 2024]
    gap = calculate(annual({2021: 90, 2022: 100, 2024: 150}), text)
    assert all(part["reason"] == "incomplete" for part in gap["results"])


def test_multi_preserves_valid_sum_when_shares_undefined(tmp_path):
    sample = report()
    sample.pages[0].blocks[1].cells[1][1] = "0"
    sample.pages[0].blocks[1].cells[2][1] = "0"
    ask = followups(
        StatisticalBook.from_evidence(sample.pre_ingest(), "zero.pdf"), tmp_path
    )
    h = ask("مجموع الصادرات والواردات 2024 وكم نسبة كل واحد من المجموع؟", llm=True)
    total, shares = h["analysis"]["results"]
    assert total["sum"] == "0" and shares["reason"] == "zero_denominator"
    assert h["answer_status"] == "partial" and "المقام" in h["answer"]
    assert "%" not in h["answer"] and len(h["sources"]) == 1


@pytest.mark.parametrize("overlap", [120, 125])
def test_multi_respects_reviewed_evidence_and_conflicts(
    tmp_path, indicator_requests, overlap
):
    from realknowledgehub_rag.retrieval import review_links
    from realknowledgehub_rag.reviews import LinkReviews

    async def run():
        books = review_pair(overlap)
        (link,) = (await review_links(books, tmp_path, discover=True)).values()
        LinkReviews(tmp_path, books).decide(link["id"], "approved", link["version"])
        return await retrieve(
            books[::-1], tmp_path, "مجموع ومتوسط الصادرات السلعية من ٢٠٢٢ إلى ٢٠٢٤"
        )

    h = asyncio.run(run())
    assert {s["page"] for s in h["sources"]} == {11, 34}
    if overlap == 125:
        assert h["answer_status"] == "conflict"
        assert "370" not in h["answer"]
    else:
        assert "370" in h["answer"] and "123.33" in h["answer"]
        assert all(r["source_indices"] == [1, 2] for r in h["analysis"]["results"])


def test_multi_specific_numerator_and_partial_results(tmp_path):
    ask = followups(
        StatisticalBook.from_evidence(report().pre_ingest(), "trade.pdf"), tmp_path
    )
    h = ask("اجمع الصادرات والواردات في ٢٠٢٤ وكم نسبة الواردات من المجموع؟")
    total, share = h["analysis"]["results"]
    assert total["sum"] == "41905" and share["share"] == "40.212385"
    assert share["rows"][0]["fact_id"] == total["rows"][1]["fact_id"]
    h = ask("كم مجموع الصادرات والواردات ٢٠٢٤ وكم نسبة البطالة من المجموع؟", llm=True)
    total, invalid = h["analysis"]["results"]
    assert h["answer_status"] == "partial" and total["sum"] == "41905"
    assert invalid["reason"] == "denominator" and not invalid["source_indices"]


def test_multi_separate_sources_map_to_correct_operations(tmp_path):
    source = report()
    other = report()
    other.pages[0].blocks[1].cells[1][0] = "Tourists"
    other.pages[0].blocks[1].cells[1][-1] = "السياح"
    other.pages[0].blocks[1].cells[1][1:3] = ["500", "400"]
    other.pages[0].blocks[1].cells.pop()
    doc = replace(
        source,
        pages=[*source.pages, replace(other.pages[0], page_idx=1)],
        page_sources=((176, 0, 200), (180, 0, 200)),
    )
    h = followups(
        StatisticalBook.from_evidence(doc.pre_ingest(), "pages.pdf"), tmp_path
    )("كم زادت الصادرات وكم زاد السياح عام ٢٠٢٤؟")
    assert [s["page"] for s in h["sources"]] == [176, 180]
    assert [r["source_indices"] for r in h["analysis"]["results"]] == [[1], [2]]
    assert "9.43% [1]" in h["answer"] and "25% [2]" in h["answer"]

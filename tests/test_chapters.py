"""Independent chapter boundaries, local footnotes and fallback safety."""

import asyncio
from copy import deepcopy

import pytest
from realsoft_pdf import Block, Page, ParseResult, Table

from realknowledgehub_rag.books import StatisticalBook
from realknowledgehub_rag.retrieval import retrieve
from realknowledgehub_rag.statistical import Plan, Unresolved
from realknowledgehub_rag.trade import question_scope, trade_answer


def chapter(title, number, idx):
    return Page(
        idx,
        "",
        "extracted",
        [Block(idx + 1, f"heading{idx}", None, f"{title}\nSection {number}")],
    )


def panel(title, value, idx, flagged=False):
    n = idx + 1
    rows = [
        ["Item", "2014⁽¹⁾" if flagged else "2014", "2013", "البيان"],
        ["Merchandise Imports", str(value), "30", "الواردات السلعية"],
        ["Merchandise Exports", "84", "40", "الصادرات السلعية"],
    ]
    blocks = [
        Block(n, f"title{idx}", None, title, role="caption"),
        Block(n, f"unit{idx}", None, "Mn. R.O", role="unit"),
        Table(n, f"table{idx}", None, "", rows, 1, [], f"panel{idx}.csv"),
    ]
    if flagged:
        blocks.append(Block(n, "note", None, "⁽¹⁾ Provisional"))
    return Page(idx, "", "extracted", blocks)


def build():
    pages = [
        chapter("Fisheries", 1, 0),
        panel("Landings", 901, 1, True),
        chapter("Foreign Trade", 2, 2),
        panel("Foreign Trade Indicators", 56, 3),
        chapter("Transport", 3, 4),
        panel("Imports by customs outlets", 400, 5),
    ]
    return ParseResult(pages, document_id="c" * 64).pre_ingest().retrieval_dict()


def load(data):
    return StatisticalBook.from_evidence(data, "synthetic.pdf")


def test_isolate_chapters_and_keep_the_full_storage_identity(tmp_path):
    data = build()
    original = deepcopy(data)
    b = load(data)
    section = question_scope(b, "كم قيمة الواردات السلعية؟")
    assert (section.start, section.stop) == (3, 5)
    assert question_scope(b, "Fisheries imports in 2014").start == 1
    assert question_scope(b, "Transport in 2014").start == 5
    view = b.chapters.view(section)
    assert view.doc_id == b.doc_id and view is b.chapters.view(section)
    assert len(view.content_list) < len(b.content_list)
    assert {x["source_page"] for x in view.released_facts} == {4}
    assert any(f.get("data_status") == "provisional" for f in b.released_facts)
    for q in ("كم قيمة الواردات السلعية؟", "Merchandise imports in 2014"):
        answer = asyncio.run(retrieve(b, tmp_path, q))
        assert answer["chapter"]["start_page"] == 3
        assert [f["value"] for f in answer["facts"]] == ["56"]
        assert "بيانات مبدئية" not in answer["answer"]
        assert [s["page"] for s in answer["sources"]] == [4]
    with pytest.raises(ValueError, match="complete book"):
        asyncio.run(view.insert(None))
    assert data == original


def test_status_is_bound_to_table_within_one_chapter():
    data = build()
    data["passages"] = [p for p in data["passages"] if p["source_page"] != 3]
    b = load(data)
    result = trade_answer(b, "Merchandise imports")
    assert result["facts"][0]["year"] == 2014
    assert result["facts"][0]["value"] == "56"
    plan = Plan(b.statistical_tables, "2014")
    plan.bind("landings")
    assert plan.provisional == {2014}
    plan.bind("foreign trade")
    assert not plan.provisional


def test_only_released_rows_and_notes_inside_the_scope_can_be_cited():
    data = build()
    b = load(data)
    view = b.chapters.view(question_scope(b, "merchandise imports"))
    p = Plan(view.statistical_tables, "2014")
    p.bind("foreign trade")
    with pytest.raises(Unresolved):
        p.add("unrelated", next(f for f in b.released_facts if f["source_page"] == 2))
    with pytest.raises(Unresolved):
        p.cite(next(t for t in b._index.passages if t["source_page"] == 6))
    assert trade_answer(b, "Fisheries exports in 2014") is None


def test_no_arbitrary_choice_between_duplicate_datasets():
    data = build()
    data["tables"][0]["retrieval_metadata"]["title"] = "Foreign Trade Indicators"
    b = load(data)
    assert trade_answer(b, "merchandise imports in 2014") is None


def test_shared_index_keeps_unrelated_graph_neighbors_out_of_results(tmp_path):
    from realknowledgehub_rag.graph import BookGraph
    from realknowledgehub_rag.retrieval import _graph_store

    b = load(build())
    view = b.chapters.view(question_scope(b, "total merchandise imports"))
    seed = next(
        x["metadata"] for x in view.content_list if x["metadata"].get("value") == "56"
    )

    async def check():
        graph = BookGraph([b])
        async with _graph_store(graph, tmp_path):
            global_hits = await graph.expand(b, [seed], {"2014"}, 10)
            local_hits = await graph.expand(view, [seed], {"2014"}, 10)
            assert global_hits["conflicts"]
            assert not local_hits["conflicts"]
            assert all(
                link["cell"]["source_page"] == 4 for link in local_hits["related"]
            )

    asyncio.run(check())


def test_semantic_fallback_does_not_import_other_chapters(tmp_path):
    b = load(build())
    answer = asyncio.run(
        retrieve(
            b,
            tmp_path,
            "Merchandise imports for an unknown commodity in 2014 from Iceland",
        )
    )
    assert answer.get("retrieval_method") != "statistical"
    assert answer["chapter"]["start_page"] == 3
    assert answer["embedding"] == "local-lexical-v1"
    assert all(s["page"] == 4 for s in answer["sources"])
    assert all(it["metadata"]["source_page"] == 4 for it in answer["suggestions"])
    import json

    (store,) = tmp_path.rglob("kv_store_text_chunks.json")
    assert len(json.loads(store.read_bytes())) == len(b.content_list)


def test_marker_only_applies_to_the_linked_column():
    data = build()
    table = data["tables"][1]
    for f in data["table_facts"]:
        if f["table_id"] == table["id"] and f["year"] == 2014:
            f["column_path"] = ["2014⁽²⁾"]
    data["passages"].append(
        dict(
            id="local_note",
            role="text",
            text="⁽¹⁾ Preliminary, estimates",
            source_page=4,
            section_path=[],
            citation="p4",
        )
    )
    assert (
        trade_answer(load(data), "Total merchandise imports")["facts"][0]["year"]
        == 2014
    )
    data["passages"][-1]["text"] = "⁽²⁾ Preliminary, estimates"
    assert (
        trade_answer(load(data), "Total merchandise imports")["facts"][0]["year"]
        == 2013
    )
    assert (
        "مبدئية"
        in trade_answer(load(data), "Total merchandise imports in 2014")["answer"]
    )


def test_front_matter_is_not_a_source_title():
    data = build()
    data["document"]["title"] = "Preface\nمقدمة"
    book = load(data)
    assert book.title == "synthetic.pdf"
    result = trade_answer(book, "Merchandise imports in 2014")
    assert "Foreign Trade · synthetic.pdf" in result["answer"]
    assert "Preface" not in result["answer"]
    assert result["sources"][0]["page"] == 4
    data["document"]["title"] = "Introduction to Statistics"
    assert load(data).title == "Introduction to Statistics"

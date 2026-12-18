"""Alternate periods, labels, amounts and ambiguity guards for exact statistical retrieval."""

import asyncio
from decimal import Decimal

import pytest
from realsoft_pdf import Block, Page, ParseResult, Table

from realknowledgehub_rag.books import StatisticalBook
from realknowledgehub_rag.retrieval import retrieve
from realknowledgehub_rag.statistical import Unresolved, pct, total
from realknowledgehub_rag.trade import trade_answer


def evidence():
    grid = [
        ["Item", "2012", "2011", "البيان"],
        ["Merchandise Imports:-", "220", "200", "الواردات السلعية:-"],
        ["- Recorded", "192", "174", "- مسجلة"],
        ["- Unrecorded", "28", "26", "- غير مسجلة"],
        ["Merchandise Exports:-", "180", "240", "الصادرات السلعية:-"],
        ["Trade Balance", "-12", "66", "الميزان التجاري"],
    ]
    blocks = [
        Block(1, "title", None, "Foreign Trade Indicators", role="caption"),
        Block(1, "unit", None, "Mn. R.O", role="unit"),
        Table(1, "stat", None, "", grid, 1, [], "stats.csv"),
    ]
    return (
        ParseResult([Page(0, "", "extracted", blocks)], page_sources=((44, 0, 200),))
        .pre_ingest()
        .retrieval_dict()
    )


def book():
    return StatisticalBook.from_evidence(evidence(), "new-edition.json")


def test_retrieve_bilingual_exact_with_changed_inputs(tmp_path):
    b = book()

    async def ask(q):
        return await retrieve(b, tmp_path, q, graph=True)

    for q in [
        "وش قيمة الواردات غير المسجلة في ٢٠١١؟",
        "How much did unrecorded imports reach in 2011?",
    ]:
        result = asyncio.run(ask(q))
        assert result["retrieval_method"] == "statistical"
        assert [f["value"] for f in result["facts"]] == ["26"]
        assert [s["page"] for s in result["sources"]] == [44]
        assert "26 مليون" in result["answer"]
    assert not list(tmp_path.rglob("vdb_chunks.json"))


def test_annual_change_keeps_direction_and_recomputes():
    b = book()
    answer = trade_answer(b, "How did imports and exports change from 2011 to 2012?")
    assert "+10.0%" in answer["answer"] and "-25.0%" in answer["answer"]
    assert len(answer["facts"]) == 4
    assert (
        trade_answer(b, "شو الميزان التجاري في ٢٠١٢؟")["facts"][0]["numeric_value"]
        == "-12"
    )


def test_decline_ambiguous_or_unavailable_matches():
    for question in (
        "واردات 2008",
        "total merchandise exports in 2011 in USD",
        "rice imports in 2011",
        "What is the average of exports for 2011 and 2012?",
        "What were electricity imports in 2011?",
    ):
        assert trade_answer(book(), question) is None
    data = evidence()
    cell = next(c for c in data["table_facts"] if c["value"] == "26")
    cell["requires_review"] = True
    assert (
        trade_answer(
            StatisticalBook.from_evidence(data, "review"), "unrecorded imports in 2011"
        )
        is None
    )


def test_incompatible_scales_or_denominators_are_not_combined():
    a = dict(unit_kind="currency", currency="OMR", scale=1000, numeric_value="1.1")
    with pytest.raises(Unresolved):
        total([a, dict(a, scale=1)])
    with pytest.raises(Unresolved):
        pct(Decimal("1"), Decimal("0"))
    assert pct(1, 16) == "6.3%"

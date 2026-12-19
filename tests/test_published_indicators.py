"""Unseen labels, periods and values for published rates and index levels."""

import asyncio
from decimal import Decimal

import pytest
from realsoft_pdf import Block, Page, ParseResult, Table

from realknowledgehub_rag.books import StatisticalBook
from realknowledgehub_rag.query import calculate, interpret
from realknowledgehub_rag.retrieval import retrieve


def panel(title, unit, row, outline):
    cells = [["Place", "2022", "2021", "المكان"], row]
    return Page(
        0,
        "",
        "extracted",
        [
            Block(1, "h", None, title, role="caption"),
            Block(1, "unit", None, unit, role="unit"),
            Table(1, "data", None, "", cells, 1, [], "rates.csv"),
        ],
        outline=(outline,),
    )


def library(old="40", new="50", scope="Tourism", unit="%"):
    page = panel(
        "Occupancy Rates by Governorate\nنسبة الإشغال حسب المحافظة",
        unit,
        ["Harbour", new, old, "الميناء"],
        scope,
    )
    return StatisticalBook.from_evidence(
        ParseResult([page]).pre_ingest().retrieval_dict(), "sample.json"
    )


def ask(book, tmp_path, text):
    return asyncio.run(retrieve(book, tmp_path, text, graph=False, llm=False))


@pytest.mark.parametrize(
    "query",
    [
        "شكثر كانت نسبة الإشغال الفندقي في الميناء في ٢٠٢٢؟",
        "كم معدل إشغال الفنادق في الميناء عام 2022؟",
        "What was the hotel occupancy rate in Harbour in 2022?",
    ],
)
def test_published_rate_is_not_missing_a_denominator(tmp_path, query):
    r = ask(library(), tmp_path, query)
    assert r["matching_cells"] == 1
    assert r["facts"][0]["value"] == "50"
    assert r["facts"][0]["source_id"] in r["sources"][0]["cell_ids"]
    assert "%" in r["answer"] and r["embedding"] is None


@pytest.mark.parametrize(
    ("old", "new", "delta"), [("40", "50", "10"), ("45", "41", "-4"), ("55", "55", "0")]
)
def test_rate_change_is_signed_points(tmp_path, old, new, delta):
    result = ask(
        library(old, new),
        tmp_path,
        "كم مقدار التغير في نسبة الإشغال الفندقي في الميناء من ٢٠٢١ إلى ٢٠٢٢؟",
    )
    assert Decimal(result["analysis"]["percentage_points"]) == Decimal(delta)
    assert "نقطة مئوية" in result["answer"]
    assert len(result["sources"][0]["cell_ids"]) == 2


@pytest.mark.parametrize(("scope", "unit"), [("Hospitals", "%"), ("Tourism", "No.")])
def test_hotel_qualifier_does_not_match_bed_occupancy_or_counts(scope, unit):
    book = library(scope=scope, unit=unit)
    q = interpret("Hotel occupancy rates in Harbour in 2022")
    assert not book.statistical_tables.named_series(q)


def test_true_fraction_still_requires_its_denominator():
    q = interpret("كم نسبة الصادرات من الواردات عام 2022؟")
    assert q.operation == "ratio" and len(q.operands) == 2


def test_no_rate_for_missing_period():
    result = calculate(
        library(), "Hotel occupancy rate change in Harbour from 2018 to 2019"
    )
    assert result["reason"] == "incomplete"


def test_relative_change_has_distinct_name_and_denominator(tmp_path):
    text = "كم نسبة التغير في الإشغال الفندقي في الميناء من ٢٠٢١ إلى ٢٠٢٢؟"
    result = ask(library(), tmp_path, text)
    assert Decimal(result["analysis"]["percentage_points"]) == 10
    assert Decimal(result["analysis"]["percent_change"]) == 25
    assert "التغير النسبي 25%" in result["answer"]
    assert "نسبة الإشغال الفندقي" in result["answer"]
    zero = ask(library("0", "8"), tmp_path, text)
    assert zero["analysis"]["percent_change"] is None
    assert "غير معرّف" in zero["answer"]


def test_date_range_is_not_a_ratio():
    result = calculate(library(), "نسبة إشغال الفنادق في الميناء من ٢٠٢١ إلى ٢٠٢٢")
    assert result["operation"] == "compare"
    assert Decimal(result["percentage_points"]) == 10


def test_price_index_and_occupancy_have_different_units():
    q = interpret("CPI for education in 2022")
    assert q.accepts({"unit_kind": "index_points"})
    assert not q.accepts({"unit_kind": "percent"})
    assert not interpret("نسبة إشغال الفنادق 2022").accepts({"unit_kind": "count"})

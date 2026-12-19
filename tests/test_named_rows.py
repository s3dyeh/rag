"""Disambiguate identically named rows using their own published headings."""

import asyncio

from realsoft_pdf import Block, Page, ParseResult, Table

from realknowledgehub_rag.books import StatisticalBook
from realknowledgehub_rag.query import calculate, interpret
from realknowledgehub_rag.retrieval import _subject_coverage, _terms, retrieve


def sample():
    pages = []
    for i, title in enumerate(("Building permits\nإباحات البناء", "New passports\nالجوازات الجديدة")):
        rows = [
            ["Area", "2025", "2024", "المنطقة"],
            ["East", str(40 + i), str(30 + i), "الشرق"],
            ["West", "28", "27", "الغرب"],
        ]
        blocks = [
            Block(i+1, f"title{i}", None, title, role="caption"),
            Block(i+1, f"unit{i}", None, "No.", role="unit"),
            Table(i+1, f"t{i}", None, "", rows, 1, [], f"t{i}.csv"),
        ]
        pages.append(Page(i, "", "extracted", blocks))
    data = ParseResult(pages).pre_ingest().retrieval_dict()
    return StatisticalBook.from_evidence(data, "example.json")


def test_ground_query_in_one_table_and_year(tmp_path):
    book = sample()
    query = "شكثر كان عدد إباحات البناء في محافظة الشرق في ٢٠٢٥؟"
    r = asyncio.run(retrieve(book, tmp_path, query, graph=False))
    assert r["matching_cells"] == 1 and r["facts"][0]["value"] == "40"
    assert r["sources"][0]["page"] == 1
    assert not r["suggestions"]
    result = calculate(book, "How much did new passports in East change from 2024 to 2025?")
    assert result["difference"] == "10"
    assert {book.annual_cells[row["fact_id"]]["source_page"] for row in result["rows"]} == {2}


def test_never_complete_a_partial_label_or_mix_years():
    book = sample()
    for text in (
        "East 2025",
        "New passports East 2031",
        "New passports East 2024 USD",
        "New passports East cancelled 2025",
        "New passports East and West 2025",
        "Change in East new passports from 2019 to 2025",
    ):
        assert not book.statistical_tables.named_series(interpret(text))


def test_subject_index_preserves_full_scan_order():
    book = sample()
    for query in ("East 2024", "شرق", "West East", "2025", "unknown"):
        terms = _terms(query)
        assert book.subject_matches(terms) == [
            uid for uid, item in book.by_id.items()
            if item["metadata"]["kind"] == "fact" and _subject_coverage(terms, item["metadata"])
        ]


def test_parent_label_on_children_does_not_make_total_ambiguous():
    rows = [
        ["Item", "2025", "2024", "البيان"],
        ["Total receipts", "70", "40", "إجمالي الإيرادات"],
        ["First", "23", "11", "الأول"],
        ["Second", "47", "29", "الثاني"],
    ]
    blocks = [
        Block(1, "unit", None, "million USD", role="unit"),
        Table(1, "t", None, "", rows, 1, [], "t.csv"),
    ]
    page = Page(0, "", "extracted", blocks, outline=("المالية العامة",))
    data = ParseResult([page]).pre_ingest().retrieval_dict()
    for f in data["table_facts"]:
        if f["row"] > 1:
            f["section_labels"] = [{"row": 1, "column": 3, "value": "إجمالي الإيرادات"}]
    book = StatisticalBook.from_evidence(data, "report.json")
    result = calculate(book, "كم مقدار التغير في إجمالي الإيرادات في المالية العامة من 2024 إلى 2025؟")
    assert result["difference"] == "30"
    assert {book.annual_cells[r["fact_id"]]["row"] for r in result["rows"]} == {1}

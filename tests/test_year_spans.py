"""Inclusive calendar ranges through parsing, grounded retrieval and calculation."""

import asyncio
from decimal import Decimal

import pytest
from realsoft_pdf import Block, Page, ParseResult, Table

from realknowledgehub_rag.books import StatisticalBook
from realknowledgehub_rag.conversation import Conversation
from realknowledgehub_rag.query import calculate, interpret
from realknowledgehub_rag.retrieval import retrieve


def sample(values):
    grid = [
        ["Item", *map(str, values), "البيان"],
        ["Sales", *map(str, values.values()), "المبيعات"],
    ]
    page = Page(
        0,
        "",
        "extracted",
        [
            Block(1, "unit", None, "No.", role="unit"),
            Table(1, "sales", None, "", grid, 1, [], "sales.csv"),
        ],
    )
    return StatisticalBook.from_evidence(ParseResult([page]).pre_ingest(), "sample.pdf")


@pytest.mark.parametrize(
    "span",
    [
        "2023-2025",
        "٢٠٢٣ – ٢٠٢٥",
        "۲۰۲۳—۲۰۲۵",
        "2023‑2025",
        "2023 إلى 2025",
        "2023 لين 2025",
        "2023 through 2025",
    ],
)
def test_all_calendar_years(span):
    for action in ("", "مجموع", "متوسط"):
        assert interpret(f"{action} المبيعات من {span}").years == (2023, 2024, 2025)


def test_calendar_range_is_distinct_from_pair_or_school_year():
    assert interpret("المبيعات 2023 و 2025").years == (2023, 2025)
    assert interpret("2023/2024 students").periods[0].label == "2023/2024"
    assert not interpret("المنتج 199-2025").series_request
    assert interpret("مبيعات يناير 2023-2025").years == (2023, 2024, 2025)


def test_every_year_is_cited_even_with_low_search_limit(tmp_path):
    b = sample({2025: 30, 2024: 75, 2023: 10})
    result = asyncio.run(
        retrieve(b, tmp_path, "اعرض المبيعات من ٢٠٢٣-٢٠٢٥", limit=1, graph=False)
    )
    assert result["matching_cells"] == 3
    assert len(result["sources"][0]["cell_ids"]) == 3
    assert [r["year"] for r in result["analysis"]["rows"]] == [2023, 2024, 2025]
    text = result["answer"]
    assert text.index("2023") < text.index("2024") < text.index("2025")
    assert "75" in text
    assert calculate(b, "مجموع المبيعات 2023-2025")["sum"] == "115"
    assert Decimal(calculate(b, "average sales 2023-2025")["average"]) == Decimal(
        "38.333333"
    )
    change = asyncio.run(retrieve(b, tmp_path, "نمو المبيعات 2023-2025", graph=False))
    assert change["analysis"]["difference"] == "20" and "2024" in change["answer"]


def test_no_assumed_zero_or_incomplete_total(tmp_path):
    b = sample({2023: 10, 2025: 30})
    answer = asyncio.run(retrieve(b, tmp_path, "المبيعات 2023-2025", graph=False))
    assert "لا توجد قيمة" in answer["answer"] and "2024" in answer["answer"]
    assert answer["matching_cells"] == 2
    assert calculate(b, "sum sales 2023-2025")["reason"] == "incomplete"


def test_conversation_and_compound_operations_share_the_span(tmp_path):
    b = sample({2023: 10, 2024: 20, 2025: 60})
    conversation = Conversation()

    async def ask(q):
        return await retrieve(b, tmp_path, q, conversation=conversation, graph=False)

    asyncio.run(ask("المبيعات في 2025"))
    r = asyncio.run(ask("و٢٠٢٣-٢٠٢٥؟"))
    assert r["matching_cells"] == 3 and "2024" in r["answer"]
    multi = calculate(b, "مجموع المبيعات 2023-2025 ومتوسطها")
    total, avg = multi["results"]
    assert total["sum"] == "90" and Decimal(avg["average"]) == 30

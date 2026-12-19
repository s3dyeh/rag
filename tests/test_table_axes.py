"""Independent synthetic tables. No yearbook fixture, network or model required."""

import asyncio
from types import SimpleNamespace

import pytest
from realsoft_pdf import Block, Page, ParseResult, Table

from realknowledgehub_rag.books import StatisticalBook
from realknowledgehub_rag.periods import Period, requested
from realknowledgehub_rag.query import interpret, calculate, resolve_direct
from realknowledgehub_rag.retrieval import retrieve
from realknowledgehub_rag.relations import related_field


def example(title, columns, values, name="East", unit="No."):
    page = Page(
        0,
        "",
        "extracted",
        [
            Block(1, "h", None, title, role="caption"),
            Block(1, "u", None, unit, role="unit"),
            Table(
                1,
                "t",
                None,
                "",
                [
                    ["Region", *[str(2010 + i) for i in range(len(values))]],
                    [name, *map(str, values)],
                ],
                1,
                [],
                "t.csv",
            ),
        ],
    )
    data = ParseResult([page]).pre_ingest().retrieval_dict()
    t = data["tables"][0]
    t["retrieval_metadata"]["title"] = title
    t["column_paths"] = [["Region"], *columns]
    for c, path in zip(data["table_facts"], columns, strict=True):
        c["column_path"] = path
        c["measure"] = " / ".join(path)
        c.pop("year", None)
        for level in path:
            if level.isdigit() and len(level) == 4:
                c["year"] = int(level)
    return StatisticalBook.from_evidence(data, "independent.json")


def ask(book, path, text):
    return asyncio.run(retrieve(book, path, text, graph=False, llm=False))


def test_subject_and_column_are_both_required(tmp_path):
    book = example(
        "Branches and employees",
        [
            ["Branches", "2023"],
            ["Employees", "2023"],
            ["Branches", "2022"],
            ["Employees", "2022"],
        ],
        [4, 72, 3, 51],
    )
    result = ask(book, tmp_path, "Number of employees in branches in East in 2023")
    assert result["matching_cells"] == 1
    assert result["facts"][0]["value"] == "72"
    assert result["facts"][0]["source_id"] in result["sources"][0]["cell_ids"]
    assert (
        calculate(book, "Change in employees in branches in East from 2022 to 2023")[
            "difference"
        ]
        == "21"
    )
    assert not book.statistical_tables.grid.resolve(
        interpret("East branches employees unknown 2023")
    )


@pytest.mark.parametrize("date", ["2021/2022", "٢٠٢١/٢٠٢٢", "2021/22", "2022/2021"])
def test_year_pair_preserves_label_and_never_matches_calendar(tmp_path, date):
    book = example("Enrolments", [["22/21"], ["21/20"]], [47, 52])
    result = ask(book, tmp_path, "Enrolments in East in " + date)
    assert "2021/2022" in result["answer"]
    assert result["facts"][0]["value"] == "47"
    assert not book.statistical_tables.grid.resolve(
        interpret("Enrolments in East 2022")
    )
    assert not any("year" in c for c in book.released_facts)


def test_school_change_preserves_periods_and_source_ids(tmp_path):
    book = example("Registrations", [["2022/23"], ["2021/22"]], [7, 9])
    result = ask(
        book,
        tmp_path,
        "How much did registrations in East change from 2021/22 to 2022/23?",
    )
    assert result["analysis"]["difference"] == "-2"
    assert all(s in result["answer"] for s in ("2021/2022", "2022/2023"))
    assert len(result["sources"][0]["cell_ids"]) == 2


def test_month_switches_axes_and_does_not_average_siblings(tmp_path):
    book = example("Average delay 2022", [["Jan"], ["Feb"]], [11, 18])
    r = ask(book, tmp_path, "What was the average delay in East in February 2022?")
    assert r["facts"][0]["value"] == "18"
    assert "فبراير 2022" in r["answer"]
    assert not r["analysis"]
    assert (
        calculate(book, "change in delay in East from January to February 2022")[
            "difference"
        ]
        == "7"
    )
    assert not resolve_direct([book], interpret("delay in East in March 2022")).bindings
    flip = example(
        "Deliveries", [["2022", "Total"], ["2022", "Private"]], [96, 55], "February"
    )
    assert (
        ask(flip, tmp_path, "Total deliveries February 2022")["facts"][0]["value"]
        == "96"
    )


def test_arabic_month_and_duplicate_column_guard(tmp_path):
    book = example("الطلبيات 2023", [["يناير"], ["مارس"]], [7, 28], "الشمال")
    r = ask(book, tmp_path, "شكثر كانت الطلبيات في الشمال في مارس ٢٠٢٣؟")
    assert r["matching_cells"] == 1 and r["facts"][0]["value"] == "28"
    assert requested("march 2023") == (Period(2023, 3),)
    for cols in ([["Jan"], ["Jan"]], [["Jan", "High"], ["Jan", "Low"]]):
        split = example("Shipments 2020", cols, [32, 63])
        assert not resolve_direct(
            [split], interpret("Shipments in East January 2020")
        ).bindings


def test_missing_column_cannot_win_on_order():
    book = example("Renewals", [["2024", "Local"], ["2024", "Remote"]], [21, 32])
    q = interpret("East local renewals 2024")
    assert len(book.statistical_tables.grid.resolve(q)) == 1
    assert not book.statistical_tables.grid.resolve(interpret("East renewals 2024"))


def test_same_heading_in_multiple_tables_needs_disambiguation():
    book = example("Renewals", [["2024", "Local"], ["2024", "Remote"]], [21, 32])
    other = example("Renewals", [["2024", "Local"], ["2024", "Remote"]], [53, 97])
    for fact in other.released_facts:
        for k in ("id", "passage_id", "table_id"):
            fact[k] += "-other"
    other._index.tables[0]["id"] += "-other"
    book._index.tables.extend(other._index.tables)
    book.released_facts.extend(other.released_facts)
    result = resolve_direct([book], interpret("East local renewals 2024"))
    assert result.issue == "ambiguous" and not result.bindings


def test_no_cross_period_substitution_when_one_month_is_absent():
    book = example("Receipts 2021", [["January"], ["March"]], [48, 52])
    q = interpret("Change in receipts in East from January to February 2021")
    assert calculate(book, q)["reason"] == "missing_period"


def test_nested_headers_need_the_correct_parent_and_leaf(tmp_path):
    paths = [
        ["2022", "North", "Retail"],
        ["2022", "North", "Wholesale"],
        ["2022", "South", "Retail"],
        ["2022", "South", "Wholesale"],
    ]
    book = example("Orders", paths, [5, 7, 8, 16], name="Electronics")
    result = ask(book, tmp_path, "Electronics retail orders in South in 2022")
    assert result["facts"][0]["value"] == "8"
    assert not resolve_direct(
        [book], interpret("Electronics retail orders in 2022")
    ).bindings


@pytest.mark.parametrize(
    "text",
    [
        "إلى أي إدارة تنتمي وحدة التدريب؟",
        "وحدة التدريب تتبع أي إدارة؟",
        "Which department does Training belong to?",
    ],
)
def test_text_field_must_come_from_one_matching_row(text):
    p = dict(
        id="p",
        table_id="t",
        source_page=8,
        citation="test",
        text="Unit: Training | الوحدات: التدريب | الإدارة\nDepartment: الموارد البشرية",
    )
    catalog = SimpleNamespace(passages={"p": p}, meta={"t": {"ref": "T8.2"}})
    result = related_field(catalog, interpret(text))
    assert result["text"] == "الموارد البشرية"
    assert result["metadata"]["source_page"] == 8
    p["confidence"] = 0.35
    assert related_field(catalog, interpret(text)) is None
    p["confidence"] = 0.95
    catalog.passages["p2"] = dict(
        p, id="p2", text=p["text"].replace("الموارد البشرية", "المالية")
    )
    assert related_field(catalog, interpret(text)) is None


def test_footnote_is_not_a_period_dimension():
    book = example("Orders", [["⁽¹⁾24/23"], ["23/22"]], [69, 72])
    r = calculate(book, "Change in orders in East from 2022/23 to 2023/24")
    assert r["difference"] == "-3"


def test_explicit_count_scale_must_be_documented():
    for text in ("عدد الطرود بالآلاف عام 2024", "Parcels in thousands in 2024"):
        q = interpret(text)
        assert not q.accepts(dict(scale=1, unit_kind="count"))
        assert q.accepts(dict(scale=1000, unit_kind="count"))


def test_empty_target_does_not_create_an_answer():
    p = dict(
        id="p",
        table_id="t",
        source_page=4,
        citation="test",
        confidence=1,
        text="Unit: Product | Division: ",
    )
    catalog = SimpleNamespace(passages={"p": p}, meta={"t": {"ref": "T4.1"}})
    assert not related_field(
        catalog, interpret("Which division does Product belong to?")
    )

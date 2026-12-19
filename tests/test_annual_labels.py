"""Check annual resolution independently of the yearbook benchmark."""

from types import SimpleNamespace

import pytest

from realknowledgehub_rag.labels import AnnualLabels
from realknowledgehub_rag.query import interpret
from realknowledgehub_rag.statistical import Row


def row(uid, name, values, *, parent="", unit="count", scale=1):
    cells = [
        dict(
            id=f"{uid}-{i}",
            subject_en=name,
            year=year,
            measure=measure,
            column_path=[str(year), measure],
            numeric_value=str(value),
            unit_kind=unit,
            scale=scale,
            section_labels=[{"value": parent}],
        )
        for i, (year, measure, value) in enumerate(values)
    ]
    return Row(cells, {"id": uid})


def index(*rows, title="New licenses"):
    return AnnualLabels(SimpleNamespace(rows={"a": rows}, titles={"a": title}))


def test_same_row_across_two_tables_prefers_annual_and_checks_overlap():
    yearly = row("y", "North", [(2021, "", 50), (2022, "", 51)])
    split = row(
        "d", "North", [(2022, "Total", 51), (2022, "Rural", 20), (2022, "Urban", 31)]
    )
    for books in ((yearly, split), (split, yearly)):
        search = index(*books)
        q = interpret("How did new licenses in North change from 2021 to 2022?")
        assert search.resolve(q) == yearly.cells
        assert (
            search.resolve(interpret("New licenses in North 2022")) == yearly.cells[1:]
        )
        assert (
            search.resolve(interpret("New licenses in North urban 2022"))
            == split.cells[2:]
        )


@pytest.mark.parametrize(
    ("value", "unit", "scale"),
    [(50, "count", 1), (51, "percent", 1), (51, "count", 1000)],
)
def test_conflicting_totals_block_resolution(value, unit, scale):
    yearly = row("y", "North", [(2022, "", 51)])
    split = row(
        "d",
        "North",
        [(2022, "Total", value), (2022, "Urban", 10)],
        unit=unit,
        scale=scale,
    )
    assert not index(yearly, split).resolve(interpret("New licenses in North 2022"))


def test_no_stitching_years_or_silently_dropping_unknown_qualifiers():
    left = row("x", "East", [(2022, "", 13)], parent="Provisional")
    right = row("y", "East", [(2023, "", 14)], parent="Final")
    search = index(left, right)
    assert not search.resolve(
        interpret("Change in East new licenses from 2022 to 2023")
    )
    assert not search.resolve(interpret("New licenses in East final 2022"))
    assert not search.resolve(interpret("New licenses in East 2022 USD"))


def test_formula_and_ordinal_are_not_product_identifiers():
    total = row("x", "4. Net receipts (1 + 2 - 3)", [(2021, "", 25)])
    other = row("y", "5. Gross receipts (1 + 2)", [(2021, "", 50)])
    assert index(total, other).resolve(interpret("Net receipts 2021")) == total.cells
    a = row("a", "Model 106", [(2021, "", 11)])
    b = row("b", "Model 107", [(2021, "", 12)])
    assert index(a, b).resolve(interpret("Model 107 2021")) == b.cells
    assert not index(a, b).resolve(interpret("Model 108 2021"))


def test_source_conjunction_does_not_trigger_sum():
    q = interpret("شكثر كان إجمالي الأصول في جدول الأصول والخصوم في ٢٠٢٣؟")
    assert not q.operation and q.years == (2023,)
    assert interpret("كم إجمالي الصادرات والواردات في ٢٠٢٣؟").operation == "sum"


def test_fragmented_arabic_label_needs_all_words_in_order():
    source = row("m", "", [(2025, "", 81)])
    source.cells[0]["subject_ar"] = "ا لم صا نع ا لص غير ة"
    search = index(source, title="المشروعات")
    assert (
        search.resolve(interpret("شكثر عدد المصانع الصغيرة في المشروعات عام ٢٠٢٥؟"))
        == source.cells
    )
    assert not search.resolve(interpret("المصانع الكبيرة في المشروعات في ٢٠٢٥"))


def test_shared_table_heading_cannot_select_the_wrong_parent():
    water = row("w", "Distribution", [(2024, "", 2)], parent="Water")
    power = row("p", "Distribution", [(2024, "", 9)], parent="Electricity")
    search = index(water, power, title="Electricity and Water")
    assert search.resolve(interpret("Electricity distribution 2024")) == power.cells
    assert search.resolve(interpret("توزيع المياه ٢٠٢٤")) == water.cells
    assert not search.resolve(interpret("Electricity and water distribution 2024"))


def test_annual_measure_and_scale_must_stay_constant():
    source = row("n", "North", [(2021, "Tickets", 51), (2022, "Visitors", 52)])
    query = interpret("change in North sales from 2021 to 2022")
    assert not index(source, title="Sales").resolve(query)
    source.cells[1].update(measure="Tickets", scale=1000)
    assert not index(source, title="Sales").resolve(query)


def test_scope_distinguishes_national_and_domestic_in_same_heading():
    a = row("h", "1. Domestic revenue", [(2024, "", 52)])
    b = row("l", "2. National revenue", [(2024, "", 36)])
    search = index(a, b, title="Domestic and National Revenue")
    for name, source in [("Domestic", a), ("National", b)]:
        q = interpret(f"{name} revenue in domestic and national revenue in 2024")
        assert search.resolve(q) == source.cells


def test_no_preference_between_conflicting_equally_specific_sources():
    query = interpret("East sales 2024")
    a = row("x", "East", [(2024, "", 444)])
    b = row("y", "East", [(2024, "", 555)])
    assert not index(a, b, title="Sales").resolve(query)

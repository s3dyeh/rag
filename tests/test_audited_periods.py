from realknowledgehub_rag.periods import (
    Period,
    annual_matches,
    cell_period,
    monthly_matches,
)


def test_confirmed_chart_period_and_currency_filter():
    cell = dict(
        subject_ar="السندات",
        period_label="2026-07",
        year=2026,
        audit_method="full_page_and_pdfium",
        indicator_context="قيمة الأوراق المالية",
        unit_kind="currency",
        column_path=["2026"],
    )
    share = dict(cell, unit_kind="percent")
    total = dict(cell, period_label="end Jul 2026")
    assert cell_period(cell, "", "") == Period(2026, 7)
    assert monthly_matches("قيمة السندات يوليو 2026", [share, cell, total]) == [cell]
    assert monthly_matches("قيمة السندات حتى نهاية يوليو 2026", [cell, total]) == [
        total
    ]
    assert monthly_matches("قيمة السندات يونيو 2026", [cell]) == []


def test_exact_year_excludes_rates_and_partial_years():
    annual = dict(audit_method="full_page_and_pdfium", period_label="2025")
    partial = dict(annual, period_label="end Jun 2025")
    change = dict(annual, period_label="2026-Q1 vs 2025-Q1")
    assert annual_matches("الإيرادات 2025", [change, partial, annual]) == [annual]
    assert cell_period(change, "", "") is None
    assert cell_period(dict(annual, period_label="2025-Q1"), "", "") is None

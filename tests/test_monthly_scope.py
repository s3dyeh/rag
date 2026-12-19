from realknowledgehub_rag.periods import monthly_matches


def test_time_scopes():
    def cell(*path):
        return {"year": 2027, "subject_ar": "إنتاج المصانع", "column_path": path}

    m = cell("2027", "يونيو")
    y = cell("الجملة نهاية يونيو", "2027")
    v = cell("نسبة التغير", "يونيو / مايو 2027")
    assert monthly_matches("إنتاج المصانع يونيو 2027", [v, y, m]) == [m]
    assert monthly_matches("إنتاج المصانع حتى نهاية يونيو 2027", [v, y, m]) == [y]
    assert monthly_matches("إنتاج المصانع يونيو 2027", [y]) == []
    assert monthly_matches("إنتاج المصانع يونيو 2027", [cell("يوليو")]) == []
    assert monthly_matches("إنتاج المصانع يونيو 2027", [cell("2026", "يونيو")]) == []
    assert len(monthly_matches("إنتاج المصانع يونيو 2027", [m, m])) == 2

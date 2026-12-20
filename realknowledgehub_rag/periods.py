"""Canonical table periods. A school year is one published interval, never two observations."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

from s3dyeh import normalize_for_search
from s3dyeh.resources import VOCABULARY, YEAR_PATTERN

_AR = (
    "يناير فبراير مارس أبريل مايو يونيو يوليو أغسطس سبتمبر أكتوبر نوفمبر ديسمبر".split()
)
_MONTHS = {
    normalize_for_search(name): i
    for names in (_AR, VOCABULARY["months"], VOCABULARY["months_short"])
    for i, name in enumerate(names, 1)
}
_MONTHS.update(
    {"ابريل": 4, "يونيه": 6, "يوليه": 7, "اغسطس": 8, "اكتوبر": 10, "sept": 9}
)
_MONTH = re.compile(r"\b(?:" + "|".join(_MONTHS) + r")\b")
_YEAR = re.compile(rf"\b{YEAR_PATTERN}\b")
_DASH = r"[-‐‑‒–—−]"
_RANGE = re.compile(
    rf"(?<![\w/])(?P<first>{YEAR_PATTERN})\s*"
    rf"(?P<sep>{_DASH}|الى|إلى|الي|حتى|لين|لغاية|to|through|until|ل)"
    rf"\s*(?:(?:سنة|سنه|عام)\s+)?(?P<last>{YEAR_PATTERN})(?![\w/])",
    re.I,
)


def year_span(text, *, words=True):
    """Only a range connector implies intervening years. Never expand a slash pair."""
    match = _RANGE.search(text)
    if not match or not words and not re.fullmatch(_DASH, match["sep"]):
        return ()
    start, end = sorted(map(int, match.group("first", "last")))
    return tuple(range(start, end + 1))


def explicit_years(text, *, words=True):
    years = tuple(dict.fromkeys(map(int, _YEAR.findall(text))))
    if len(years) == 2:
        return year_span(text, words=words) or years
    return years


_PAIR = re.compile(r"(?<![\d/])((?:19|20)?\d\d)\s*/\s*((?:19|20)?\d\d)(?![\d/])")
_SCHOOL = re.compile(
    r"\b(?:school|education|academic|students?|academic year|financial year|fiscal|التعليم|تعليم|المدارس|الدراسي|الاكاديمي|المالي|المالية)\b"
)


@dataclass(frozen=True, order=True)
class Period:
    year: int
    month: int = 0  # -1 is a split year, keyed by the ending year

    @property
    def label(self):
        if self.month == -1:
            return f"{self.year - 1}/{self.year}"
        if self.month:
            return f"{_AR[self.month - 1]} {self.year}"
        return str(self.year)


def _end(match):
    a, b = match.groups()
    # Short pairs are common in compact RTL headers, in either order.
    x, y = int(a), int(b)
    if len(a) == len(b) == 4:
        return max(x, y) if abs(x - y) == 1 else None
    anchor = x if len(a) == 4 else y if len(b) == 4 else (1900 if x >= 70 else 2000) + x
    other = y if anchor % 100 == x % 100 else x
    if (anchor + 1) % 100 == other % 100:
        return anchor + 1
    if (anchor - 1) % 100 == other % 100:
        return anchor
    return None


def school_years(text, *, short=False):
    return tuple(
        dict.fromkeys(
            end
            for m in _PAIR.finditer(text)
            if (short or max(map(len, m.groups())) == 4) and (end := _end(m))
        )
    )


def months(text):
    return tuple(dict.fromkeys(_MONTHS[m[0]] for m in _MONTH.finditer(text)))


def requested(text):
    """Return non-calendar periods only. Do not turn mixed ranges into a lookup."""
    intervals = school_years(text, short=bool(_SCHOOL.search(text)))
    if intervals:
        if _YEAR.search(_PAIR.sub("", text)) or months(text):
            return ()
        return tuple(Period(y, -1) for y in intervals)
    ms = months(text)
    years = explicit_years(text)
    if ms and years:
        if len(years) == 1:
            return tuple(Period(years[0], m) for m in ms)
        if len(ms) == 1:
            return tuple(Period(y, ms[0]) for y in years)
        pairs = re.findall(rf"({_MONTH.pattern})\s+({_YEAR.pattern})", text)
        if len(pairs) == len(ms) == len(years):
            return tuple(Period(int(y), _MONTHS[m]) for m, y in pairs)
    return ()


def without_dates(text):
    return _MONTH.sub(
        " ", _YEAR.sub(" ", _PAIR.sub(lambda m: " " if _end(m) else m[0], text))
    )


@lru_cache(maxsize=8192)
def header(text):
    text = normalize_for_search(text)
    return (
        school_years(text, short=True),
        months(text),
        tuple(map(int, _YEAR.findall(text))),
    )


def cell_period(f, caption, row):
    """Most specific time heading wins. Never infer a date from another data row."""
    if f.get("audit_method") and (label := f.get("period_label")):
        if re.fullmatch(r"\d{4}", label):
            return Period(int(label))
        if match := re.fullmatch(r"(\d{4})-(0[1-9]|1[0-2])", label):
            return Period(int(match[1]), int(match[2]))
        if label.startswith(("end ", "Jan-")) and " vs " not in label:
            dates = requested(normalize_for_search(label.split("-")[-1]))
            if len(dates) == 1 and dates[0].month > 0:
                return dates[0]
        # A comparison, quarter or index weight is never an annual observation.
        return None
    path = " ".join(f.get("column_path", ())) or f.get("measure", "")
    years, ms, calendar = header(path)
    row_years, rm, _ = header(row)
    if not years and not calendar and row_years:
        years = row_years
    spans, _, dates = header(caption)
    if not years and not calendar:
        years = spans
    if years:
        if len(years) == 1 and not ms:
            return Period(years[0], -1)
        return None
    if len(ms) > 1 or len(rm) > 1 or (ms and rm and ms != rm):
        return None
    year = f.get("year")
    if not year:
        choices = set(calendar or dates)
        if len(choices) != 1:
            return None
        year = choices.pop()
    if calendar and set(calendar) != {year}:
        return None
    return Period(year, (ms or rm or (0,))[0])


_CUMULATIVE = re.compile(
    r"\b(?:حتى نهاية|نهاية|تراكمي|تراكمية|through|until|end|ytd|year to date)\b"
)
_CHANGE = re.compile(
    r"\b(?:التغير|التغيير|تغير|التضخم|نمو|النمو|changes?|growth|inflation)\b"
)
_FILLER = re.compile(
    r"\b(?:في|خلال|حتى|نهاية|تراكمي|تراكمية|شهر|عام|سنة|كم|ما|هو|عدد|of|the|in|through|end|until|ytd|month|how|many|number)\b"
)


def _words(text):
    return {
        re.sub(r"^ال(?=[ء-ي]{3})", "", w)
        for w in re.findall(r"[^\W\d_]+", _FILLER.sub(" ", without_dates(text)))
    }


@lru_cache(maxsize=16384)
def _period_text(text):
    return normalize_for_search(text)


def monthly_matches(query, facts):
    """Constrain a single dated lookup to the requested measure and period grain."""
    key = normalize_for_search(query)
    targets = requested(key)
    if len(targets) != 1 or targets[0].month <= 0:
        return None
    target = targets[0]
    terms = _words(key)
    if not terms:
        return None
    cumulative = bool(_CUMULATIVE.search(key))
    change = bool(_CHANGE.search(key))
    best = None
    winners = []
    for f in facts:
        axis = _period_text(" ".join(f.get("column_path", [])))
        subject = _period_text(
            " ".join(f.get(k, "") for k in ("subject_ar", "subject_en"))
        )
        grain = axis if months(axis) else subject
        if f.get("audit_method") and not change:
            if cell_period(f, "", "") != target or not scope_matches(query, f):
                continue
            context = _period_text(f.get("indicator_context", "") + " " + f.get("indicator", ""))
            available = _words(subject + " " + axis + " " + context)
            if "traded" in available:
                available.add("متداولة")
            if f.get("unit_kind") == "index":
                available.update(_words(normalize_for_search("الرقم القياسي مؤشر index")))
            if not terms <= available or not terms & _words(subject + " " + axis):
                continue
            if terms & {"قيمة", "value"} and f["unit_kind"] == "percent" and not terms & {"نسبة", "share"}:
                continue
            if terms & {"نسبة", "share", "percent"} and f["unit_kind"] != "percent":
                continue
        else:
            if not terms <= _words(subject + " " + axis):
                continue
            if target.month not in months(grain) or cumulative != bool(
                _CUMULATIVE.search(grain)
            ):
                continue
        years = set(explicit_years(axis))
        if f.get("year"):
            years.add(int(f["year"]))
        if not years:
            years = set(explicit_years(subject))
        if years != {target.year} or (
            not change and (_CHANGE.search(axis) or len(months(axis)) > 1)
        ):
            continue
        names = [
            _words(normalize_for_search(f.get(k, "")))
            for k in ("subject_ar", "subject_en")
        ]
        total = bool(re.search(r"\b(?:اجمالي|total|الجملة)\b", key))
        score = (
            int(any(name == terms for name in names)),
            int(bool(months(axis))),
            int(bool(_CHANGE.search(axis)) == change),
            int(total and bool(re.search(r"\b(?:الجملة|total|اجمالي)\b", axis))),
            int(bool({"جملة", "total", "اجمالي"} & _words(subject))),
        )
        if best is None or score > best:
            best = score
            winners = []
        if score == best:
            winners.append(f)
    return winners


def annual_matches(query, matches):
    """Keep period comparisons and partial-year totals out of exact annual lookups."""
    if not matches or not all(f.get("audit_method") for f in matches):
        return matches
    key = normalize_for_search(query)
    years = explicit_years(key)
    if (len(years) != 1 or months(key) or _CHANGE.search(key) or _CUMULATIVE.search(key)
            or re.search(r"\b(?:الربع|ربع|quarter|q[1-4])\b", key)):
        return matches
    annual = [f for f in matches if f.get("period_label") == str(years[0])]
    return annual or matches


def scope_matches(query, fact):
    key = normalize_for_search(query)
    if fact.get("audit_method") and (label := fact.get("period_label")):
        if " vs " in label:
            return bool(_CHANGE.search(key))
        return bool(_CUMULATIVE.search(key)) == label.startswith(("end ", "Jan-"))
    path = normalize_for_search(" ".join(fact.get("column_path", ())))
    return bool(_CUMULATIVE.search(key)) == bool(_CUMULATIVE.search(path)) and (
        bool(_CHANGE.search(key)) or not _CHANGE.search(path)
    )

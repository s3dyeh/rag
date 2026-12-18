"""Identify a single changing dimension from released cells, independently of chat UI."""

import re
from functools import cache, lru_cache

from babel import Locale

from .books import label_key, subject_name
from .language import spelling_key


@cache
def _countries():
    # Use the same CLDR territory names as the PDF dependency. Also accept the
    # short headings found in Gulf yearbooks and their dotted abbreviations.
    names = {}
    for lang in ("ar", "en"):
        for code, name in Locale.parse(lang).territories.items():
            if len(code) == 2 and code.isalpha():
                names[spelling_key(label_key(name))] = code
    for code, labels in {
        "SA": ("السعودية", "المملكة العربية السعودية", "KSA", "K.S.A"),
        "AE": ("الإمارات", "UAE", "U.A.E"),
        "OM": ("سلطنة عمان",),
        "QA": ("دولة قطر",),
        "KW": ("دولة الكويت",),
        "BH": ("مملكة البحرين",),
    }.items():
        for label in labels:
            names[spelling_key(label_key(label))] = code
    return names


def _country_code(text):
    key = spelling_key(label_key(text))
    return _countries().get(key)


def country_request(subject):
    """Only a full country name, optionally prefixed with a conjunction."""
    if not subject:
        return None
    return _country_code(subject) or _country_code(subject.removeprefix("و").strip())


@lru_cache(maxsize=4096)
def _split_place(text):
    # Strip a list position only when it prefixes a country name.
    key = spelling_key(label_key(text))
    name = re.sub(r"^\d+ ", "", key)
    if code := _countries().get(name):
        return code, ""
    # A bilingual heading can repeat the same territory on multiple lines.
    words = name.split()
    for i in range(1, len(words)):
        left, right = " ".join(words[:i]), " ".join(words[i:])
        a, b = _countries().get(left), _countries().get(right)
        if a and a == b:
            return a, ""
    # A country qualifier can be part of a row name, e.g. "الصادرات في قطر".
    for i in range(1, len(words)):
        if code := _countries().get(" ".join(words[i:])):
            return code, re.sub(
                r"\b(?:في|الى|من|to|in|from)$", "", " ".join(words[:i])
            ).strip()
    return None, key


def coordinates(cell):
    """Keep measure and row subject distinct, including country columns."""
    fields = (subject_name(cell), cell.get("measure", ""), cell.get("country", ""))
    parts = [_split_place(text) for text in fields]
    places = {code for code, _ in parts if code}
    # Never pick one of two places in a bilateral series.
    return frozenset(places), tuple(label for _, label in parts)


def unit_key(cell):
    kind = cell.get("unit_kind")
    name = cell.get("currency") or cell.get("unit_en") or cell.get("unit")
    if not kind or (kind != "percent" and not name):
        return None
    return kind, label_key(name or "%"), str(cell.get("scale", 1))


def _scope(cell):
    return tuple(
        cell.get(k)
        for k in (
            "table_id",
            "gender",
            "nationality",
            "age_group",
            "period",
            "quarter",
            "month",
        )
    )


def comparison_axis(book, first, last):
    """Return (axis, reason). A different table is not proof of comparability."""
    if not unit_key(first) or unit_key(first) != unit_key(last):
        return "", "incompatible_units"
    if first["year"] != last["year"]:
        if first["id"] in book.series_ids(last["id"]):
            return "year", ""
        return "", "multiple_dimensions"
    if _scope(first) != _scope(last):
        return "", "multiple_dimensions"
    (a, x), (b, y) = coordinates(first), coordinates(last)
    if len(a) > 1 or len(b) > 1:
        return "", "multiple_dimensions"
    if a != b:
        if a and b and x == y:
            return "country", ""
        return "", "multiple_dimensions"
    if sum(left != right for left, right in zip(x, y, strict=True)) == 1:
        return "indicator", ""
    return "", "missing_pair"


def sibling_ids(book, anchor, year, *, country=None, indicator=None):
    """Carry the unchanged coordinates when a user names just one new dimension."""
    places, labels = coordinates(anchor)
    if len(places) != 1:
        return frozenset()
    target = spelling_key(book.resolve_subject(indicator)) if indicator else None
    matches = set()
    for uid, cell in book.annual_cells.items():
        if cell["year"] != year or _scope(cell) != _scope(anchor):
            continue
        other, fields = coordinates(cell)
        if country:
            if (
                other == {country}
                and fields == labels
                and unit_key(cell) == unit_key(anchor)
            ):
                matches.add(uid)
        elif places == other and target in fields:
            changed = [
                right
                for left, right in zip(labels, fields, strict=True)
                if left != right
            ]
            if changed == [target]:
                matches.add(uid)
    return frozenset(matches)


def _term(text):
    # A country may qualify an indicator before or after its name.
    code, name = _split_place(text)
    if not code:
        words = name.split()
        for i in range(1, len(words)):
            if code := _countries().get(" ".join(words[:i])):
                return code, " ".join(words[i:])
    return code, name


def _terms(left, right):
    a, x = _term(left)
    b, y = _term(right)
    if a and b:
        # "الصادرات بين السعودية والإمارات" shares the indicator.
        return ((a, x or y), (b, y or x))
    # "الصادرات والواردات في قطر" shares the country.
    return ((a or b, x), (b or a, y))


def _matching_cells(book, q, country, indicator):
    canonical = spelling_key(book.resolve_subject(indicator))
    exact, partial = [], []
    words = set(indicator.split())
    for cell in book.annual_cells.values():
        if q.years and cell["year"] not in q.years:
            continue
        if not q.accepts(cell):
            continue
        places, fields = coordinates(cell)
        if places != ({country} if country else set()):
            continue
        names = (*fields, label_key(cell.get("subject_en", "")))
        if not indicator or indicator in names or canonical in names:
            exact.append(cell)
        elif (
            country
            and len(words) > 1
            and any(words <= set(label.split()) for label in fields)
        ):
            # A partial product name must match the row itself, never a table caption.
            partial.append(cell)
    return exact or partial


def direct_cells(book, q):
    """Find two unambiguous published observations without joining books."""
    terms = _terms(*q.operands)
    if terms[0] == terms[1]:
        return (), "missing_pair"
    if len(q.years) > 1:
        return (), "multiple_dimensions"
    if any(not country and not name for country, name in terms):
        return (), "missing_pair"
    sides = [_matching_cells(book, q, *term) for term in terms]
    if not all(sides):
        return (), "country_scope" if any(
            place for place, _ in terms
        ) else "missing_pair"
    if not q.years:
        common = set.intersection(*({cell["year"] for cell in side} for side in sides))
        if len(common) != 1:
            return (), "pair_year"
        sides = [[c for c in side if c["year"] in common] for side in sides]
    if any(len(side) != 1 for side in sides):
        return (), "ambiguous_pair"
    return tuple(side[0] for side in sides), ""

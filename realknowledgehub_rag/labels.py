"""Resolve annual cells from complete bilingual labels, without reading answer values as keywords."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from realsoft_pdf import normalize_for_search
from realsoft_pdf.semantic_facts import _unit

IN_THOUSANDS = re.compile(r"\b(?:بالالاف|بالآلاف|in thousands)\b")
_REQUEST = frozenset(
    "عدد قيمه سجل حسب في من الي علي التي تم جدول محافظه عام سنه ما كم "
    "figure for number no the of by in on at a an and from table و".split()
)
# Limited inflection and equivalent statistical terminology. Keep contrasts
# such as gross/net, male/female, public/private and non-oil distinct.
_EQUIVALENTS = (
    "اجمالي جمله total",
    "زوار زائرين زائرون visitors visitor",
    "متحف متاحف museum museums",
    "عامل عاملون عاملين مشتغلون مشتغلين عماله workers employment",
    "عماني عمانيين عمانيون omani",
    "وافد وافدون وافدين expatriate expatriates",
    "سكان population",
    "قطاع sectors sector قطاعات",
    "مطلوبات مطالبات claims",
    "تقديرات estimates estimated",
    "استخدام استخدامات use uses used usage",
    "تجاري تجاريه commercial",
    "دبلوماسي دبلوماسيه diplomatic",
    "زراعي زراعيه agriculture",
    "انتاج production",
    "متاح disposable",
    "صافي net",
    "كهرباء electricity",
    "مياه water",
    "توزيع distribution",
    "اسعار price prices",
    "مؤقت مؤقته temp temporary",
    "خاص private",
    "مؤسسات enterprises",
    "عامه public",
    "خيول horses",
    "حمير وحمير donkeys",
    "جاريه current",
    "خارجي abroad",
    "تحويلات transfers",
    "قومي national",
    "دخل income",
    "مبلغ notified notifiable",
    "قياسي index",
    "امراض diseases",
    "سكني منزلي residential",
    "حالات cases",
    "نسبه rates rate percentage",
    "غاز gas",
    "حكومي حكومه حكوميه government",
    "شهادات certificates",
    "جرار جرارات",
    "مركبات مركبه vehicles vehicle",
    "مسجله مسجل registered",
    "taxi taxis",
    "area areas",
    "اخرى other others",
    "اشغال occupancy",
    "فندقي فندقيه فندق فنادق hotel hotels",
    "سياحه tourism hospitality",
    "استهلاك consumption consumed consm مستهلكه",
    "صناعي industrial",
    "ملابس clothing",
    "احذيه footwear",
    "general overall",
    "نجوم نجمه stars star",
    "عدوي infection",
    "رئوي pulmonary",
    "سل السل tuberculosis",
    "بكتيري bacterial",
    "بروسيلا بروسيله brucellosis",
    "نكاف mumps",
    "ابل جمال camels",
    "ماعز goats",
    "ضان اغنام sheep",
    "ابقار cows",
    "اسماك سمكي fish",
    "طن ton tons",
    "مواليد birth births",
    "وفيات death deaths",
    "consumer مستهلك مستهلكين",
    "producer منتج منتجين",
)
_ALIASES = {
    normalize_for_search(word): group.split()[0]
    for group in _EQUIVALENTS
    for word in group.split()
}
_VARIANTS = str.maketrans("یکھىة", "يكهيه")
_NOTE = re.compile(r"⁽[⁰¹²³⁴⁵⁶⁷⁸⁹]+⁾|⁾[⁰¹²³⁴⁵⁶⁷⁸⁹]+⁽")
_ENUM = re.compile(
    r"^\s*(?:\d{1,2}\s*[.]\s+(?!\d)|[a-zء-ي]\s*[-–]\s*(?=[^\W\d_]))", re.I
)


def _clean_label(text):
    """Ignore row ordinals and arithmetic notes but retain ranges and product codes."""
    text = _NOTE.sub("", text.replace("ـ", ""))
    # A formula following a numbered line refers to sibling lines. An age
    # interval in an unnumbered label is still part of the indicator.
    if re.match(r"^\s*\d+\s*[.]\s", text):
        text = re.sub(r"\(\s*\d+\s*(?:[+−-]\s*\d+\s*)+\)\s*$", "", text)
    text = _ENUM.sub("", text)
    text = re.sub(r"^ھ\s*-\s*", "", text)
    text = re.sub(
        r"\s*\((?:all licensees|جميع الشركات المرخصة)\)\s*$", "", text, flags=re.I
    )
    text = re.sub(r"^\d{1,2}\s*-\s+(?=[^\W\d_])", "", text)
    # Remove only an acronym made from this label's own initials.
    acronym = re.search(r"\(\s*([A-Z]{2,8})\s*\)\s*$", text)
    if (
        acronym
        and acronym[1] == "".join(w[0] for w in text[: acronym.start()].split()).upper()
    ):
        text = text[: acronym.start()]
    return re.sub(
        r"\(([^()]+)\)",
        lambda m: " " if _unit(re.sub(r"^000\b", "(000)", m[1].strip())) else m[0],
        text,
    )


def _label_terms(text):
    text = IN_THOUSANDS.sub(" ", normalize_for_search(text).translate(_VARIANTS))
    text = re.sub(r"\bالعمر المتوقع عند الولاده\b", "توقع الحياه عند الولاده", text)
    text = re.sub(r"\b(?:التهاب السحايا|meningitis)\b", "meningitis", text)
    text = re.sub(r"\b(?:المكورات السحائيه|المكوره السحائيه)\b", "meningococcal", text)
    text = re.sub(
        r"\b(?:الجد(?:ي)?ري المائي|الحماق|chicken ?pox)\b", "chickenpox", text
    )
    text = re.sub(r"\bcpi\b", "consumer price index", text)
    text = re.sub(r"\bppi\b", "producer price index", text)
    text = re.sub(r"\b(?:معدل|نسبه) (?:ال)?اشغال\b", "نسبه اشغال", text)
    text = re.sub(r"\b(?:بال|لل|ل)(?=فنادق\b)", "", text)
    text = re.sub(r"\b(?:ال)?نسبه مئويه\b", "نسبه", text)
    text = re.sub(r"\b(?:النسبي|relative)\b(?=\s+(?:في|of|in)\b)", "", text)
    text = re.sub(r"\b(?:percentage points?|نقط[هة] مئويه|نقاط مئويه)\b", "نسبه", text)
    if re.search(r"\b(?:المؤشر|القياسي|اسعار|قياسي)\b", text):
        text = re.sub(r"\bالعام\b", "general", text)
    text = re.sub(r"\bمؤشر (?:اسعار|الاسعار)\b", "قياسي اسعار", text)
    text = re.sub(r"\bوقود السيارات\b", "gasoline", text)
    text = re.sub(r"\bgross (?=national|domestic)", "اجمالي ", text)
    text = re.sub(r"\b(?:بجميع القطاعات|all sectors)\b", "اجمالي", text)
    text = re.sub(r"\bالعالم الخارجي\b", "خارجي", text)
    text = re.sub(r"\b(?:الرقم|الارقام) القياسي[ه]?\b", "قياسي", text)
    # Some right-to-left PDF text runs split the lam-alef ligature.
    text = re.sub(r"(?<=[ء-ي])\s+لا\s+(?=[ء-ي])", "لا", text)
    text = re.sub(r"\bا\s+لا\s*(?=[ء-ي])", "الا", text)
    text = re.sub(r"\bجميع\b(?=\s+ال)", "اجمالي", text)
    text = re.sub(
        r"\b(?:investment|current|capital|development) exp\b",
        lambda m: m[0] + "enditure",
        text,
    )
    text = re.sub(r"\b(?:ب?جميع|كل) (?:ال)?انواع(?:ها|ه)?\b", "اجمالي", text)
    text = re.sub(r"\b(?:للاسعار|لاسعار)\b", "اسعار", text)
    words = set()
    for word in re.findall(r"[^\W_]+", text):
        word = re.sub(r"^(?:وال|بال|لل|ال)(?=[ء-ي]{3})", "", word)
        if word not in _REQUEST:
            words.add(_ALIASES.get(word, word))
    return frozenset(words)


def indicator(text):
    """Return the expected unit family and a display name for a published series."""
    terms = _label_terms(text)
    if {"قياسي", "اسعار"} <= terms:
        if "consumer" in terms:
            return "index_points", "مؤشر أسعار المستهلك"
        if "producer" in terms:
            return "index_points", "مؤشر أسعار المنتجين"
        return "index_points", "مؤشر الأسعار"
    if "اشغال" in terms and terms & {"نسبه", "فندقي"}:
        return "percent", "نسبة الإشغال الفندقي" if "فندقي" in terms else "نسبة الإشغال"
    if {"كهرباء", "استهلاك"} <= terms and not terms & {
        "cost",
        "expenditure",
        "تكلفه",
        "مصروفات",
    }:
        return "energy", "استهلاك الكهرباء"
    return None, ""


def _headings(row, title, parents_with_children):
    first = row.cells[0]
    text = " ".join([title, *row.passage.get("section_path", ())])
    headings = " ".join(h["value"] for h in first.get("section_labels", ()))
    context = _label_terms(text)
    parents = _label_terms(headings)
    if first.get("unit_kind") == "percent":
        context |= {"نسبه"}
        if {"اشغال", "سياحه"} <= context:
            context |= {"فندقي"}
    if first.get("row") in parents_with_children:
        context |= {"اجمالي"}
    # Only treat quantity as a filler for a documented physical quantity.
    if first.get("unit_kind") in {"ton", "kg", "barrel", "scf"}:
        context |= {"كميه"}
    if "امراض" in context and "مبلغ" in context:
        context |= {"حالات"}
    if "حالات" in context:
        context |= {"عنها"}
    if "عامل" in context and (
        {"عماني", "وافد"}
        & _label_terms(first.get("subject_ar", "") + " " + first.get("subject_en", ""))
    ):
        context |= {"nationality"}
    return context, parents


def _names(first):
    labels = [first.get("subject_" + lang, "") for lang in ("ar", "en")]
    # A reference at both language edges can be printed in reversed order.
    notes = [set(re.findall(r"[()]\s*(\d{1,2})\s*[()]", s)) for s in labels]
    shared = notes[0] & notes[1]
    for label in labels:
        name = _clean_label(label)
        if first.get("unit_kind") == "year":
            name = re.sub(r"\s*\((?:years?|سنة)\)\s*$", "", name, flags=re.I)
        if first.get("unit_kind") == "births_per_woman":
            name = re.sub(r"\s*/?\s*\(\s*(?:births?|مولود)\b.*$", "", name, flags=re.I)
            name = re.sub(r"^معدل\s+", "", name)
        if shared:
            name = re.sub(
                r"[()]\s*(\d{1,2})\s*[()]",
                lambda m: "" if m[1] in shared else m[0],
                name,
            )
        terms = _label_terms(name)
        if terms:
            yield terms
        # A gasoline grade has a numeric designation. Keep its fuel family
        # mandatory even when the query omits the printed M prefix.
        if re.fullmatch(r"\s*-?M-\d{2,3}\s*", name, re.I) and any(
            "gasoline" in _label_terms(h["value"])
            for h in first.get("section_labels", ())
        ):
            yield terms - {"m"} | {"gasoline"}


def _unit_key(c):
    return (c.get("unit_kind"), c.get("currency"), c.get("scale"))


def _select(row, years, question, extra):
    """Bind each year independently to one measure; a split needs an explicit label."""
    by_year = defaultdict(list)
    for cell in row.cells:
        if cell["year"] in years and question.accepts(cell):
            if not extra or extra <= _label_terms(cell.get("measure", "")):
                by_year[cell["year"]].append(cell)
    if not by_year:
        return None
    selected = {}
    breakdown = False
    for year, cells in by_year.items():
        if len(cells) > 1:
            if extra:
                return None
            # A breakdown may corroborate a yearly series. Never substitute
            # a subcategory for an unspecified aggregate.
            cells = [
                f
                for f in cells
                if "اجمالي" in _label_terms(f.get("column_path", [""])[-1])
            ]
            breakdown = True
        if len(cells) != 1:
            return None
        selected[year] = cells[0]
    if (
        len({_unit_key(c) for c in selected.values()}) != 1
        or len({_label_terms(c.get("measure", "")) for c in selected.values()}) != 1
    ):
        return None
    return selected, breakdown


@dataclass
class _Candidate:
    cells: dict
    split: bool
    title: frozenset
    parents: frozenset
    name: frozenset

    @property
    def table(self):
        return next(iter(self.cells.values())).get("table_id")


def _prefer(rows, predicate):
    matched = [row for row in rows if predicate(row)]
    return matched or rows


def _choose(rows, years, terms, requested_title):
    if requested_title:
        rows = [r for r in rows if requested_title <= r.title]
    if not rows:
        return []
    # A fully qualified parent is stronger than an incidental chapter title.
    # Without a requested subgroup prefer an unpartitioned row within that table.
    # "Total" alone describes the hierarchy, not the subject. A named
    # aggregate is preferable to an unrelated total under a broad caption.
    if "اجمالي" in terms:
        rows = _prefer(rows, lambda r: r.name != {"اجمالي"} and "اجمالي" in r.title)
    if len({r.name for r in rows}) == 1:
        same_table = len({r.table for r in rows}) == 1
        anchored = [
            r for r in rows if r.parents and r.parents <= terms and r.parents - r.name
        ]
        if not anchored and same_table and all(r.parents for r in rows):
            # "Production" under Water vs Electricity. Their shared table
            # title mentions both; the nearest parent identifies the row.
            anchored = [r for r in rows if r.parents & (terms - r.name)]
        if anchored:
            rows = anchored
        elif same_table or rows[0].name == terms:
            rows = _prefer(rows, lambda r: not r.parents)
    complete = [r for r in rows if not r.split and set(years) == r.cells.keys()]
    if not complete:
        return []
    if len(complete) > 1:
        # An annual series may repeat in a general indicator table. Prefer
        # the more specific caption only when the printed numbers agree.
        complete = _prefer(
            complete, lambda r: all(c.get("unit_kind") for c in r.cells.values())
        )
        complete = _prefer(complete, lambda r: terms <= r.name | r.title)
    if len(complete) != 1:
        return []
    selected = complete[0]
    for other in rows:
        if other is selected:
            continue
        for y, cell in other.cells.items():
            reference = selected.cells[y]
            if not reference.get("unit_kind") or Decimal(
                reference["numeric_value"]
            ) != Decimal(cell["numeric_value"]):
                return []
            if cell.get("unit_kind") and _unit_key(reference) != _unit_key(cell):
                return []
    return [selected.cells[y] for y in years]


def _fragments(text):
    """Compact a broken Arabic name or a complete parenthesized alternative only."""
    for part in [text, *re.findall(r"\(([^()]+)\)", text)]:
        words = normalize_for_search(part).translate(_VARIANTS).split()
        if sum(len(w) == 1 for w in words) < 2:
            continue
        key = "".join(words)
        if re.fullmatch("[ء-ي]{6,}", key):
            yield key


class AnnualLabels:
    """Per-view inverted index. Never resolve a tie by source order or similarity."""

    def __init__(self, catalog):
        self.index = defaultdict(list)
        self.fragments = defaultdict(list)
        for tid, rows in catalog.rows.items():
            parents_with_children = {
                h["row"]
                for row in rows
                for h in row.cells[0].get("section_labels", ())
                if "row" in h
            }
            consumption = None
            for row in rows:
                context, parents = _headings(
                    row, catalog.titles[tid], parents_with_children
                )
                # Some releases indent consuming sectors with a dash instead
                # of repeating the consumption heading in each row's metadata.
                cell = row.cells[0]
                label = cell.get("subject_en", "") + " " + cell.get("subject_ar", "")
                scope = (parents, _unit_key(cell))
                if "استهلاك" in _label_terms(label) and cell.get("unit_kind") in {
                    "GWh",
                    "MWh",
                }:
                    consumption = scope
                elif consumption == scope and label.lstrip().startswith(("-", "–")):
                    parents |= {"استهلاك"}
                else:
                    consumption = None
                for key in _fragments(row.cells[0].get("subject_ar", "")):
                    self.fragments[key].append((row, context, parents))
                for terms in set(_names(row.cells[0])):
                    self.index[min(terms)].append((row, terms, context, parents))

    def _entries(self, terms, subject):
        for word in sorted(terms):
            yield from self.index.get(word, ())
        if self.fragments:
            words = normalize_for_search(subject).translate(_VARIANTS).split()
            for i in range(len(words)):
                for n in range(1, min(6, len(words) - i) + 1):
                    span = words[i : i + n]
                    for row, context, parents in self.fragments.get("".join(span), ()):
                        yield row, _label_terms(" ".join(span)), context, parents

    def resolve(self, q):
        if q.anchor_book or q.steps or q.issue or q.pair or q.window or not q.subject:
            return []
        lookup = not q.operation and len(q.years) == 1
        if not (lookup or q.series_request):
            return []
        terms = _label_terms(q.subject)
        if len(terms) < 2 and not (terms and terms <= {"مواليد", "وفيات"}):
            return []
        years = set(q.years)
        # Retain the role of the table caption when both its words occur
        # in competing indicators (e.g. domestic and national aggregates).
        parts = re.split(r"\b(?:جدول|in table|in)\s+", q.normalized)
        requested_title = frozenset()
        focus = terms
        if len(parts) > 1:
            for part in parts[1:]:
                suffix = _label_terms(part) & terms
                # "in [place/sector]" is usually part of the requested row.
                # Split only explicit table scopes or overlapping indicator names.
                if not re.search(
                    r"\b(?:جدول|table)\b", q.normalized
                ) and not suffix & _label_terms(parts[0]):
                    continue
                if len(suffix) >= 2 and any(
                    suffix <= title
                    for w in terms
                    for _, _, title, _ in self.index.get(w, ())
                ):
                    requested_title = suffix
                    focus = terms & _label_terms(parts[0])
                    break
        candidates = {}
        for row, name, context, parents in self._entries(terms, q.subject):
            if not name or not name <= focus:
                continue
            extra = terms - name - context - parents
            if hit := _select(row, years, q, extra):
                key = row.passage["id"]
                if key not in candidates or len(name) > len(candidates[key].name):
                    candidates[key] = _Candidate(*hit, context, parents, name)
        requested = q.years
        if q.operation == "series" and len(candidates) == 1:
            only = next(iter(candidates.values()))
            requested = tuple(y for y in requested if y in only.cells)
        return _choose(list(candidates.values()), requested, terms, requested_title)

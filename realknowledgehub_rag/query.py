"""Conservative annual calculations over the PDF library's released dimensions."""

import re
from dataclasses import dataclass, replace
from decimal import Decimal, localcontext
from functools import cached_property

from realsoft_pdf import compare
from realsoft_pdf.resources import VOCABULARY, YEAR_PATTERN

from . import multi
from .books import StatisticalBook, label_key, observation_name
from .dimensions import comparison_axis, country_request, direct_cells
from .language import normalize_question, requested_units, spelling_key
from .labels import IN_THOUSANDS, indicator
from .periods import Period, explicit_years, requested, without_dates, year_span
from .reviews import approved_series, conflicting_years

_LOW = r"ادنى|اقل|اوطى|انزل|lowest|min"
_HIGH = r"اعلى|اكبر|اكثر|highest|max"
_VERSUS = r"مقابل|versus|vs"
_OPERATIONS = {
    "growth": r"(?:ال)?(?:نمو|تغير|تغيير|زياد[ةه]|ارتفاع|انخفاض|تراجع|نقصان|نزول|هبوط|صعود)|هبطت?|زادت?|ارتفعت?|صعدت?|انخفضت?|نزلت?|تراجعت?|نقصت?|طاحت?|قلت|طلعت?|growth|change|grew|grow|increased?|decreased?",
    "compare": rf"قارن|مقارنة|فرق|الفرق|قارنه|compare|comparison|difference|{_VERSUS}",
    "rank": rf"رتب|ترتيب|الترتيب|(?:ال)?(?:{_LOW}|{_HIGH})(?!\s+من\b)|rank|ranking",
    "average": r"(?:ال)?متوسط|المعدل الحسابي|average|mean",
    "sum": r"(?:ال)?مجموع|اجمع|جمع|زائد|sum|plus|add",
    "subtract": r"اطرح|طرح|ناقص|minus|subtract",
    "divide": r"اقسم|قسمة|قسمه|تقسيم|مقسوم[ةه]?|divide|divided",
}
_YEAR = re.compile(rf"\b{YEAR_PATTERN}\b")
_FILLERS = set(
    "ما هو هي كم بلغ بلغت احسب معدل نسبة نسبه مقدار قيمة في بين من الي خلال لعام عام سنة سنوات الاعوام السنوات حسب عامي و الى سنويا السنوي لسنة "
    "بينهم بينهما لهم كلهم كانت كان فيه فيها حق حقها لي لنا عامين سنتين سنتي بالمئة بالمائة "
    "the of for in between from to and a by years year annual rate percentage percent did what how much was were calculate show me".split()
)
_COMPARISONS = {"growth", "compare"}
_SERIES_OPS = _COMPARISONS | {"series", "sum", "average", "rank"}
_ORDERED = {"subtract", "divide", "ratio", "share"}
_PAIR_OPS = _ORDERED | {"rank", "compare", "sum", "average", "shares"}
_CLAUSE = re.compile(
    r"\b(?:(?:كم|ما|وش|شو|شنو|ايش|شكثر|احسب|عطني|اعطني|معدل|نسبة|نسبه)\s+)*"
    r"(?:"
    + "|".join(_OPERATIONS.values())
    + rf"|{multi.SHARE_WORDS}|(?:ال)?اجمالي|نسبتهم|حصتهم|تمثل|تشكل)"
    r"(?:هم|هما|ها|ه)?\b"
)
_INFIX = rf"{_VERSUS}|ناقص|minus|زائد|plus|تقسيم|مقسوم[ةه]?|divided"
_RATIO = re.compile(
    r"\b(?:(?:ال)?نسب[ةه](?: (?:ال)?مئوي[ةه])?|حص[ةه]|تمثل|يمثل|تشكل|يشكل|percentage of|ratio of)\s+"
    r"(.+?)\s+(?:من|الى|الي|على|to|of)\s+(.+)"
)
_ACTIONS = {
    "compare": "الفرق بين",
    "sum": "مجموع",
    "average": "متوسط",
    "shares": "حصة كل طرف من مجموع",
    "subtract": "ناقص",
    "ratio": "كنسبة من",
    "divide": "مقسوم على",
}


@dataclass(frozen=True)
class Question:
    original: str
    normalized: str
    operation: str | None = None
    years: tuple[int, ...] = ()
    subject: str = ""
    ascending: bool = False
    issue: str = ""
    resolved: str = ""
    anchor_book: str = ""
    series: frozenset[str] = frozenset()
    operands: tuple[str, ...] = ()
    pair: tuple[str, ...] = ()
    axis: str = ""
    steps: tuple["Question", ...] = ()
    window: int = 0
    periods: tuple[Period, ...] = ()
    bindings: tuple[str, ...] = ()

    @property
    def effective(self):
        return self.resolved or self.original

    @property
    def comparison(self):
        return self.operation in _COMPARISONS

    @property
    def series_request(self):
        return self.operation in _SERIES_OPS and len(self.years) >= 2

    @property
    def needs_baseline(self):
        return self.comparison or self.operation == "subtract"

    @cached_property
    def units(self):
        return requested_units(self.effective)

    @cached_property
    def indicator_info(self):
        return indicator(self.normalized)

    @cached_property
    def in_thousands(self):
        return bool(IN_THOUSANDS.search(self.normalized))

    def accepts(self, fact):
        if self.in_thousands and fact.get("scale") != 1000:
            return False
        if (
            self.anchor_book
            and fact.get("id", fact.get("source_id")) not in self.series
        ):
            return False
        kind, _ = self.indicator_info
        if kind == "energy":
            if fact.get("unit_kind") not in {"GWh","MWh","kWh"}:
                return False
        elif kind and fact.get("unit_kind") != kind:
            return False
        # A growth percentage may be requested for an underlying monetary series.
        units = (
            self.units - {"percent"}
            if self.comparison or self.operation in {"ratio", "share"}
            else self.units
        )
        return not units or fact.get("currency", fact.get("unit_kind")) in units

    @property
    def metadata(self):
        return {
            "original": self.original,
            "normalized": self.normalized,
            **({"years": list(self.years)} if self.series_request else {}),
            **({"periods": [p.label for p in self.periods]} if self.periods else {}),
            **({"indicator": self.indicator_info[1]} if self.indicator_info[1] else {}),
            **({"resolved": self.resolved} if self.resolved else {}),
            **({"axis": self.axis} if self.axis else {}),
            **({"operations": [s.operation for s in self.steps]} if self.steps else {}),
            "intent": self.operation or self.issue or "lookup",
        }

    def lookup(self, book: StatisticalBook) -> str:
        if self.operation or not self.subject:
            return self.normalized
        resolved = book.resolve_subject(self.subject)
        if resolved == self.subject:
            return self.normalized
        return re.sub(
            rf"\b{re.escape(self.subject)}\b",
            lambda _: resolved,
            self.normalized,
            count=1,
        )


def _operands(tokens):
    """Preserve conjunctions until both sides have a name. A pair of years alone has none."""
    words = [
        w
        for w in tokens
        if (w not in _FILLERS or w in {"و", "and"})
        and w not in {"ايهما", "ايهم", "مين", "منو", "وش", "which", "higher", "lower"}
    ]
    for i in range(1, len(words)):
        word = words[i]
        if word in {"و", "ام", "او", "ولا", "مع", "and", "or", "with", "vs"}:
            right = words[i + 1 :]
        elif word.startswith(("وال", "وصادرات", "وواردات")) or (
            word.startswith("و") and country_request(word)
        ):
            right = [word[1:], *words[i + 1 :]]
        else:
            continue
        if right:
            return " ".join(words[:i]), " ".join(right)
    return ()


def _operand_text(key, ops):
    """Keep the denominator and subtraction direction explicit before stripping fillers."""
    if not ops and indicator(key)[0] == "percent" and re.search(
        rf"\b(?:من|from)\s+{YEAR_PATTERN}\s+(?:الى|الي|to)\s+{YEAR_PATTERN}\b",key
    ):
        return "compare", key, ""
    if (not ops or ops == ["sum"]) and (ratio := _RATIO.search(key)):
        left, right = ratio.groups()
        total = re.match(r"(?:مجموع|اجمالي|المجموع)\s+(.+)", right)
        if total and re.search(r"\s+و", total[1]):
            return "share", total[1], left
        return "ratio", f"{left} vs {right}", ""
    if not ops and re.search(r"\b(?:ال)?اجمالي\b", key):
        # Keep a single published total as a lookup. Only add two named items.
        stripped = re.sub(r"\b(?:ال)?اجمالي\b", " ", key)
        # A conjunction in the source title does not imply adding two indicators.
        body = re.split(r"\b(?:في جدول|حسب جدول|from table|in table)\b", stripped)[0]
        if _operands(re.findall(r"[^\W_]+", _YEAR.sub(" ", body))):
            return "sum", stripped, ""
    if len(ops) != 1:
        return None, key, ""
    op = ops[0]
    text = re.sub(
        rf"\b(?:{_OPERATIONS[op]})\b",
        lambda m: " vs " if re.fullmatch(_INFIX, m[0]) else " ",
        key,
    )
    if op == "subtract" and re.search(r"\b(?:اطرح|طرح|subtract)\b", key):
        parts = re.split(r"\b(?:من|from)\b", text, maxsplit=1)
        if len(parts) == 2:
            text = f"{parts[1]} vs {parts[0]}"
    if op == "divide":
        text = re.sub(r"\b(?:على|علي|by)\b", " vs ", text)
    if op == "growth":
        text = re.sub(r"\b(?:او|or|هل|صار|صارت|حصل|التغيرات)\b", " ", text)
    return op, text, ""


def _content(words):
    return " ".join(w for w in words if w not in _FILLERS and w != "vs")


def interpret(question: str) -> Question:
    """Split only coordinated requests. Every clause uses the same parser."""
    parts = multi.split_clauses(question, _CLAUSE)
    if parts:
        steps = multi.plan(parts, _single, explicit_years)
        if steps:
            return Question(
                question, normalize_question(question), "multi", steps=steps
            )
        return Question(question, normalize_question(question), issue="ambiguous")
    return _single(question)


def _single(question: str) -> Question:
    key = normalize_question(question)
    span = year_span(key)
    ops = [
        op for op, words in _OPERATIONS.items() if re.search(rf"\b(?:{words})\b", key)
    ]
    if periods := requested(key):
        subject = without_dates(key)
        if span and len(periods) == len(span) and all(p.month > 0 for p in periods):
            periods = tuple(sorted(periods))
            if not ops or len(ops) == 1 and ops[0] in _SERIES_OPS:
                return Question(
                    question,
                    key,
                    ops[0] if ops else "series",
                    span,
                    subject,
                    periods=periods,
                    axis="period",
                )
        # Preserve the original periods for evidence and display. Date pairs
        # represent one interval even when both years are written in full.
        if len(periods) == 1 and (
            not ops
            or ops == ["average"]
            and not re.search(r"\b(?:احسب|calculate)\b", subject)
        ):
            return Question(
                question,
                key,
                subject=subject,
                years=(periods[0].year,),
                periods=periods,
            )
        if len(periods) == 2 and "average" in ops and len(ops) == 2:
            ops.remove("average")
        if len(periods) == 2 and len(ops) == 1 and ops[0] in _COMPARISONS:
            periods = tuple(sorted(periods))
            return Question(
                question,
                key,
                ops[0],
                tuple(p.year for p in periods),
                subject,
                axis="period",
                periods=periods,
            )
        return Question(question, key, issue="ambiguous", periods=periods)
    if not re.search(r"[^\W_]", key):
        return Question(question, key, issue="missing_subject")
    # "نسبة ... من 2023-2025" asks for published values, not a denominator.
    if (
        not ops
        and len(span) > 1
        and (year_span(key, words=False) or indicator(key)[0] != "percent")
    ):
        return _annual_question(
            question, key, "series", span, _range_subject(key), False
        )
    op, text, numerator = _operand_text(key, ops)
    # Only "subtract B from A" can reorder the dates. Keep a year before
    # the numerator in questions like "في ٢٠٢٤ كم نسبة الواردات من الصادرات؟".
    stated_years = explicit_years(
        text if op == "subtract" else key, words=op not in _COMPARISONS | _ORDERED
    )
    if not op and not ops:
        if re.search(r"\b(?:نسبتهم|نسبتها|نسبته|النسبة|النسبه|نسبة|نسبه)[?!. ]*$", key):
            return Question(question, key, issue="denominator")
        # Keep numeric constraints in the query even when the subject is respelled.
        subject = " ".join(
            w
            for w in re.findall(r"[^\W_]+", key)
            if w not in VOCABULARY["search_stop_words"] and not _YEAR.fullmatch(w)
        )
        issue = "missing_subject" if not subject or subject == "و" else ""
        return Question(question, key, subject=subject, years=stated_years, issue=issue)
    if not op:
        return Question(question, key, issue="ambiguous")
    # Connectors between dates do not separate two named indicators.
    clean = re.sub(
        rf"(?<=\d)\s+(?:و|and|vs)\s+(?=(?:(?:عام|سنة)\s+)?{YEAR_PATTERN}\b)", " ", text
    )
    clean = _YEAR.sub(" ", clean)
    low = bool(re.search(rf"\b(?:ال)?(?:{_LOW})\b", key))
    high = bool(re.search(rf"\b(?:ال)?(?:{_HIGH})\b", key))
    if low and high:
        return Question(question, key, issue="ambiguous")
    words = re.findall(r"[^\W_]+", clean)
    if op in _PAIR_OPS and (sides := _operands(words)):
        if (
            op in {"sum", "average", "divide", "subtract", "ratio"}
            and len(stated_years) == 2
            and sides[0] == sides[1]
        ):
            return _annual_question(question, key, op, stated_years, sides[0], low)
        if numerator:
            target = spelling_key(
                _content(re.findall(r"[^\W_]+", _YEAR.sub(" ", numerator)))
            )
            names = [spelling_key(side) for side in sides]
            if target not in names:
                return Question(question, key, issue="denominator")
            if names[1] == target:
                sides = sides[::-1]
        # Keep the intact heading as well. An internal conjunction may be part
        # of one published series, e.g. النقل والتخزين or oil and gas.
        heading = " ".join(w for w in words if w not in _FILLERS or w in {"و", "and"})
        return Question(question, key, op, stated_years, heading, low, operands=sides)
    if numerator or (op == "ratio" and len(stated_years) < 2):
        return Question(question, key, issue="denominator")
    subject = _content(words)
    if op in _COMPARISONS:
        subject = re.sub(r"\b(?:النسبي|relative)\b", "", subject).strip()
    return _annual_question(question, key, op, stated_years, subject, low)


def _range_subject(key):
    words = re.findall(r"[^\W_]+", _YEAR.sub(" ", key))
    return _content(
        w
        for w in words
        if w
        not in {
            "اعرض",
            "اعرضلي",
            "وريني",
            "الفترة",
            "الفتره",
            "فترة",
            "فتره",
            "حتى",
            "through",
            "until",
            "list",
            "each",
            "yearly",
            "لكل",
        }
    )


def _annual_question(question, key, op, stated_years, subject, low):
    years = list(stated_years) if op in _ORDERED else sorted(stated_years)
    if len(years) == 1 and op in _COMPARISONS:
        years.insert(0, years[0] - 1)
    issue = ""
    if not subject:
        issue = "missing_subject"
    elif op in _ORDERED and len(years) != 2:
        issue = "missing_pair"
    elif len(years) < 2 and (op != "rank" or years):
        issue = "specify_years"
    return Question(
        question,
        key,
        op,
        tuple(years),
        subject,
        low,
        issue,
        axis="year" if op in _COMPARISONS and not issue else "",
    )


def bind_comparison(book, cells, q):
    """Use one dimension check and evidence binding for direct and contextual pairs."""
    axis, reason = comparison_axis(book, *cells)
    if reason:
        return replace(q, issue=reason)
    if axis == "year":
        return None
    if q.operation not in _PAIR_OPS:
        return replace(q, issue="multiple_dimensions")
    if q.operation == "compare" and re.search(r"\b(?:ال)?نسب[ةه]\b", q.normalized):
        return replace(q, issue="denominator")
    left, right = map(observation_name, cells)
    subject = f"{left} و {right}"
    year = cells[-1]["year"]
    if q.operation == "rank":
        full = f"{'الأقل' if q.ascending else 'الأعلى'} بين {subject}"
    elif q.operation == "share":
        full = f"نسبة {left} من مجموع {subject}"
    elif q.operation in _ORDERED:
        full = f"{left} {_ACTIONS[q.operation]} {right}"
    else:
        full = f"{_ACTIONS[q.operation]} {subject}"
    full += f" عام {year}"
    return replace(
        q,
        issue="",
        resolved=full,
        normalized=normalize_question(full),
        subject=subject,
        years=(year,),
        anchor_book=book.doc_id,
        pair=tuple(c["id"] for c in cells),
        axis=axis,
    )


def resolve_direct(books, q):
    if q.bindings:
        return q
    if (
        not q.anchor_book
        and not q.steps
        and not q.issue
        and (q.periods or len(books) == 1 and q.years)
    ):
        bound = []
        for b in books:
            ids = b.statistical_tables.grid.resolve(q)
            if (ids == () and not q.operation and len(q.periods) == 1
                    and q.periods[0].month > 0 and not q.comparison):
                from .periods import monthly_matches

                scoped = monthly_matches(q.normalized, b.numeric_cells.values()) or []
                compatible = [f for f in scoped if q.accepts(f)]
                if len(compatible) > 1:
                    return replace(q, issue="ambiguous")
                if compatible:
                    ids = (compatible[0]["id"],)
            if ids is None:
                return replace(q, issue="ambiguous")
            if ids:
                bound.append((b, ids))
        if len(bound) == 1:
            b, ids = bound[0]
            return replace(
                q,
                bindings=ids,
                operands=(),
                anchor_book=b.doc_id if len(books) > 1 else "",
            )
        if q.periods:
            return replace(q, issue="ambiguous" if bound else "missing_period")
    if q.steps and not q.issue:
        resolved = {}
        steps = []
        for step in q.steps:
            key = step.operands, step.years, frozenset(step.units)
            reverse = step.operands[::-1], *key[1:]
            if (
                step.operands
                and not step.issue
                and (key in resolved or reverse in resolved)
            ):
                book, cells = resolved.get(key) or resolved[reverse]
                if key not in resolved:
                    cells = cells[::-1]
                step = bind_comparison(book, cells, step) or replace(
                    step, issue="multiple_dimensions"
                )
            elif step.operands and not step.pair:
                step = resolve_direct(books, step)
                if step.pair:
                    book = next(b for b in books if step.anchor_book == b.doc_id)
                    resolved[key] = (
                        book,
                        tuple(book.annual_cells[uid] for uid in step.pair),
                    )
            steps.append(step)
        docs = {step.anchor_book for step in steps if step.anchor_book}
        if len(docs) > 1:
            return replace(q, issue="ambiguous_pair")
        return replace(q, steps=tuple(steps), anchor_book=next(iter(docs), ""))

    if (
        not q.operation
        and not q.issue
        and re.search(r"\b(?:ال)?نسب[ةه]\b", q.normalized)
        and not any(b.has_subject(q.subject) for b in books)
    ):
        # A published rate, e.g. نسبة البطالة, can be read without division.
        # Do not report a currency amount as a percentage of an unspecified base.
        if not any(
            cell.get("unit_kind") == "percent"
            for b in books
            for cell in b.statistical_tables.narrow(q, b.search_facts(q.normalized))
        ):
            return replace(q, issue="denominator")
    if not q.operands or q.pair or q.issue:
        return q
    matches = []
    reason = "missing_pair"
    for book in books:
        cells, issue = direct_cells(book, q)
        if cells:
            matches.append((book, cells))
        elif issue != "missing_pair":
            reason = issue
    if len(matches) > 1:
        return replace(q, issue="ambiguous_pair")
    if not matches:
        if reason in {"missing_pair", "multiple_dimensions"} and any(
            b.has_subject(q.subject) for b in books
        ):
            return _annual_question(
                q.original, q.normalized, q.operation, q.years, q.subject, q.ascending
            )
        return replace(q, issue=reason)
    book, cells = matches[0]
    return bind_comparison(book, cells, q) or replace(q, issue="multiple_dimensions")


def _calculation_result(q, group, axis="year"):
    """Use the PDF baseline and ranks. Only explicit arithmetic follows operand order."""
    operation, ascending = q.operation, q.ascending
    rows, unit = [dict(row) for row in group["rows"]], group["unit"]
    result = {"operation": operation, "unit": unit, "rows": rows, "axis": axis}
    for row in rows:
        if axis == "year":
            row["year"] = int(row["label"])
        if operation != "rank":
            row.pop("rank")
        # Use the non-baseline row, regardless of how labels sort.
        for field in ("difference", "percent_change", "percentage_points"):
            if field in row:
                value = row.pop(field)
                if (
                    q.needs_baseline
                    and row["member_id"] != group["baseline"]
                    and ((axis == "year" and q.comparison) or field != "percent_change")
                ):
                    result[field] = value
    if axis == "year" and "percentage_points" in result and q.comparison and re.search(
        r"\b(?:نسب[ةه] (?:ال)?(?:تغير|نمو|ارتفاع|انخفاض)|التغير النسبي|(?:relative|percent(?:age)?) (?:change|growth))\b",
        q.normalized,
    ):
        # A percentage-point delta is an absolute gap. Only compute relative
        # change on explicit request and with a positive baseline.
        base = Decimal(next(r["value"] for r in rows if r["member_id"]==group["baseline"]))
        result["percent_change"] = format(Decimal(result["percentage_points"]) * 100 / base, ".6f") if base>0 else None
    if axis == "year" and operation in _ORDERED:
        rows.sort(key=lambda row: q.years.index(row["year"]))
        if operation == "subtract" and rows[0]["member_id"] == group["baseline"]:
            # PDF computes non-baseline minus baseline. Respect A minus B in either order.
            key = "percentage_points" if "percentage_points" in result else "difference"
            result[key] = format(Decimal(result[key]).copy_negate(), "f")
    if operation == "rank":
        result["ascending"] = ascending
        if ascending:
            last = max(row["rank"] for row in rows)
            for row in rows:
                row["rank"] = last + 1 - row["rank"]
        rows.sort(key=lambda r: r["rank"])
    elif operation in {"sum", "average", "ratio", "divide", "share", "shares"}:
        if (
            operation in {"sum", "share", "shares"}
            and unit.get("unit_kind") == "percent"
        ):
            return dict(result, reason="non_additive")
        with localcontext() as ctx:
            ctx.prec = 100
            # Groups belong to a single request. Shares and averages reuse
            # the exact, unrounded total of the same released observations.
            if "_total" not in group:
                group["_total"] = sum(Decimal(r["value"]) for r in rows)
            total = group["_total"]
            if operation == "sum":
                result["sum"] = format(total, "f")
            elif operation == "average":
                result["average"] = format(total / len(rows), ".6f")
            else:
                divisor = (
                    total
                    if operation in {"share", "shares"}
                    else Decimal(rows[1]["value"])
                )
                if not divisor:
                    return dict(result, reason="zero_denominator")
                factor = 1 if operation == "divide" else 100

                def portion(row):
                    return format(Decimal(row["value"]) * factor / divisor, ".6f")

                if operation == "shares":
                    result["shares"] = [portion(row) for row in rows]
                else:
                    result[operation] = portion(rows[0])

    return result


def _project(cells, subject, axis, baseline):
    """Run the PDF comparison engine over one verified dimension with unique member IDs."""
    first = next(iter(cells.values()))
    unit = {
        k: first[k] for k in ("unit", "unit_kind", "currency", "scale") if k in first
    }
    facts = [dict(c, id=str(y), passage_id=str(y)) for y, c in cells.items()]
    observations = [
        dict(
            measure_id="series",
            fact_id=f["id"],
            value=f["numeric_value"],
            dimensions={axis: f["id"]},
        )
        for f in facts
    ]
    data = {
        "passages": [{"id": f["id"]} for f in facts],
        "table_facts": facts,
        "analytics": {
            "dimensions": [{"id": axis, "label": axis}],
            "dimension_members": [
                dict(id=f["id"], label=f["id"], dimension_id=axis, level=0)
                for f in facts
            ],
            "measures": [
                dict(id="series", label=subject, unit=unit, dimension_ids=[axis])
            ],
            "observations": observations,
            "measure_index": {"series": range(len(facts))},
        },
    }
    (group,) = compare(data, "series", by=axis, baseline=baseline)
    return group


def _project_once(cache, key, cells, q, subject, axis, baseline):
    # Ask the PDF engine for deltas once. Each operation selects only the
    # fields it needs and keeps the original comparison rows immutable.
    if key not in cache:
        cache[key] = _project(
            cells,
            subject,
            axis,
            baseline if q.needs_baseline or cache.get("multi") else None,
        )
    return _calculation_result(q, cache[key], axis)


def _pair_result(book, q, cache):
    # Slot order follows the user's questions. Subtract the second from the first.
    cells = {i: book.annual_cells[uid] for i, uid in enumerate(q.pair, 1)}
    result = _project_once(cache, ("pair", q.pair), cells, q, q.subject, q.axis, 2)
    for row in result["rows"]:
        cell = cells[int(row["member_id"])]
        row.update(fact_id=cell["id"], year=cell["year"], label=observation_name(cell))
    return dict(result, subject=q.subject)


def _reviewed_result(series, q, years, subject, cache):
    """Project the checked annual slice onto the same PDF comparison and aggregation code."""
    op = q.operation
    if "reason" in series:
        return {"operation": op, **series}
    if conflicts := conflicting_years(series["evidence"]):
        return {
            "operation": op,
            "reason": "conflict",
            "conflicting_years": conflicts,
            **series,
        }
    by_year = {}
    for cell in series["evidence"]:
        by_year.setdefault(cell["year"], cell)
    if len(by_year) < 2 or (years and sorted(by_year) != years):
        return {"operation": op, "reason": "incomplete"}
    key = (
        "approved",
        tuple((c["book"]["doc_id"], c["source_id"]) for c in by_year.values()),
    )
    result = _project_once(cache, key, by_year, q, subject, "year", min(by_year))
    if "rows" not in result:
        return result
    for row in result["rows"]:
        cell = by_year[row["year"]]
        row.update(fact_id=cell["source_id"], book=cell["book"])
    return dict(result, subject=subject, measure=subject, context=[], **series)


def calculate(
    book: StatisticalBook, question: str | Question, *, reviewed=None
) -> dict | None:
    """Resolve an exact annual series before computing. Never aggregate vector hits."""
    q = interpret(question) if isinstance(question, str) else question
    q = resolve_direct([book], q)
    if q.steps and not q.issue:
        cache = {"multi": True}
        return multi.combine(
            [
                dict(_calculate_one(book, step, reviewed, cache), request=step.original)
                for step in q.steps
            ]
        )
    return _calculate_one(book, q, reviewed, {})


def _calculate_one(book, q, reviewed, cache):
    op = q.operation
    if q.issue:
        return {"operation": op, "reason": q.issue} if op else {"reason": q.issue}
    if not op:
        return None
    if q.bindings:
        cells = {i: book.numeric_cells[uid] for i, uid in enumerate(q.bindings, 1)}
        if any(not c.get("unit_kind") for c in cells.values()):
            return {"operation": op, "reason": "incompatible_units"}
        result = _project_once(
            cache, ("bound", q.bindings), cells, q, q.subject, "year", 1
        )
        for row in result["rows"]:
            i = int(row["member_id"])
            year = q.years[i - 1] if q.periods else cells[i]["year"]
            row.update(fact_id=cells[i]["id"], year=year, label=str(year))
            if q.periods:
                row["period"] = q.periods[i - 1].label
        return dict(result, subject=q.subject)
    if q.pair:
        return _pair_result(book, q, cache)
    subject, years = q.subject, sorted(q.years)
    if q.units:
        subject = " ".join(
            word for word in subject.split() if word.upper() not in q.units
        )
        if not subject:
            return {"operation": op, "reason": "missing_subject"}
    subject = book.resolve_subject(subject)
    key = ("subject", subject)
    if key not in cache:
        cache[key] = book.search_facts(subject)
    matches = [fact for fact in cache[key] if q.accepts(fact)]
    # A general table caption can mention exports on every row, including imports.
    direct = [
        f
        for f in matches
        if any(label_key(f.get(k, "")) == subject for k in ("subject_ar", "subject_en"))
    ]
    if not reviewed and not direct and (not matches or len(matches) > len(years)):
        matches = book.statistical_tables.narrow(q, matches)
    ids = {f["id"] for f in direct or matches}
    if q.window:
        latest = max(
            (book.annual_cells[uid]["year"] for uid in ids if uid in book.annual_cells),
            default=None,
        )
        if not latest:
            return {"operation": op, "reason": "incomplete"}
        years = list(range(latest - q.window + 1, latest + 1))
    if reviewed and direct:
        books, links = reviewed
        key = ("links", frozenset(ids), tuple(years))
        if key not in cache:
            cache[key] = approved_series(books, links, book, ids, years)
        if series := cache[key]:
            return _reviewed_result(series, q, years, subject, cache)
    if op == "series":
        # A lookup may report gaps. Calculations must still cover every year.
        available = {
            book.annual_cells[uid]["year"] for uid in ids if uid in book.annual_cells
        }
        years = [y for y in years if y in available]
        if not years:
            return {"operation": op, "reason": "incomplete"}
    key = ("years", frozenset(ids), tuple(years))
    if key not in cache:
        cache[key] = book.annual_groups(
            ids, years, compare=q.needs_baseline or bool(cache.get("multi") and years)
        )
    options = cache[key]
    if len(options) != 1:
        return {"operation": op, "reason": "ambiguous" if options else "incomplete"}
    group = options[0]
    result = _calculation_result(q, group)
    result.update(
        subject=subject, measure=group["measure_label"], context=group["context"]
    )
    return result

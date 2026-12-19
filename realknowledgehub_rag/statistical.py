"""Exact plans over released tables, keeping the physical evidence for every operand."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from functools import cached_property

from realsoft_pdf import normalize_for_search
from realsoft_pdf.semantic_facts import _markers

from .answers import _citation, _sources, number
from .labels import AnnualLabels
from .grid import Grid
from .language import normalize_question
from .periods import explicit_years


class Unresolved(Exception):
    """This operation needs another scope or has no unambiguous published input."""


def one(items):
    items = list(items)
    if len(items) != 1:
        raise Unresolved
    return items[0]


def val(f):
    return Decimal(f["numeric_value"])


def same_unit(facts):
    return one(
        {
            (f.get("unit_kind"), f.get("currency"), f.get("scale"), f.get("unit"))
            for f in facts
        }
    )


def total(facts):
    same_unit(facts)
    return sum(val(f) for f in facts)


def pct(n, d):
    if d <= 0:
        raise Unresolved
    return (
        str((Decimal(100) * n / d).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))
        + "%"
    )


def signed(n):
    return ("+" if n > 0 else "") + number(n)


def label(text):
    return (
        re.sub(r"^[\s\d.()\-–]+", "", text).replace(" / ", " ").replace("ـ", "").strip()
    )


@dataclass
class Row:
    cells: list
    passage: dict

    @property
    def name(self):
        return label(
            self.cells[0].get("subject_ar") or self.cells[0].get("subject_en", "")
        )

    @cached_property
    def key(self):
        return normalize_for_search(
            " ".join(self.cells[0].get("subject_" + lang, "") for lang in ("en", "ar"))
        )

    def matches(self, pattern):
        return re.search(pattern, self.key) is not None

    def cell(self, year, kind="currency", measure=""):
        return one(
            f
            for f in self.cells
            if f["year"] == year
            and f.get("unit_kind") == kind
            and re.search(measure, normalize_for_search(f.get("measure", "")))
        )


class Catalog:
    """A physical row can span multiple years or put the years on separate rows."""

    def __init__(self, book):
        self.book = book
        self.meta = {t["id"]: t["retrieval_metadata"] for t in book._index.tables}
        self.titles = {
            tid: normalize_for_search(m.get("title") or "")
            for tid, m in self.meta.items()
        }
        self.rows = defaultdict(list)
        cells = defaultdict(list)
        for f in book.annual_cells.values():
            cells[f["passage_id"]].append(f)
        for p in book._index.passages:
            if items := cells.get(p["id"]):
                self.rows[p["table_id"]].append(Row(items, p))
        self.charts = book._index.document.get("chart_scopes", [])
        self.passages = {p["id"]: p for p in book._index.passages}
        self.citations = {
            p["id"]: (p["source_page"], p["citation"])
            for p in (*self.passages.values(), *self.charts)
        }
        self._status_notes = defaultdict(set)
        tables_per_page = defaultdict(set)
        for p in self.passages.values():
            if "table_id" in p:
                tables_per_page[p["source_page"]].add(p["table_id"])
        # Some publishers append a second clause to a provisional note.
        # Use a matching numbered heading on a single-table page only.
        for p in self.passages.values():
            if "table_id" in p:
                continue
            for line in p["text"].splitlines():
                if not re.match(
                    r"^\s*(?:⁽[⁰¹²³⁴⁵⁶⁷⁸⁹]+⁾|\(\d+\)|\*{1,2})\s*(?:provisional|preliminary|مبدئي)\b",
                    normalize_for_search(line),
                    re.I,
                ):
                    continue
                for location in (p, *p.get("also_on", [])):
                    ids = tables_per_page[location["source_page"]]
                    if len(ids) == 1:
                        self._status_notes[next(iter(ids))].update(_markers(line))

    @cached_property
    def grid(self):
        return Grid(self)

    @cached_property
    def _named_rows(self):
        return AnnualLabels(self)

    def named_series(self, question):
        return self._named_rows.resolve(question)

    def narrow(self, question, matches):
        """One fallback for lookups and comparisons. Respect prior restrictions."""
        named = self.named_series(question)
        if named:
            # Full-text matches can come solely from unrelated captions.
            # Preserve a competing exact subject or a previous scoped match.
            if not matches or all(f in matches for f in named):
                return named
            if len(matches) > len(question.years) and not any(
                normalize_for_search(f.get("subject_"+lang,"")) == question.subject
                for f in matches for lang in ("ar","en")
            ):
                return named
        return matches

    def provisional(self, fact):
        if fact.get("data_status"):
            return fact["data_status"] == "provisional"
        markers = self._status_notes.get(fact["table_id"])
        return bool(
            markers
            and any(
                str(fact["year"]) in normalize_for_search(header)
                and markers & _markers(header)
                for header in fact.get("column_path", [])
            )
        )

    def tables(self, pattern):
        return [
            k
            for k, title in self.titles.items()
            if k in self.rows and re.search(pattern, title)
        ]

    def select(self, pattern, *, unit_kind=None):
        keys = self.tables(pattern)
        if unit_kind:
            keys = [
                key
                for key in keys
                if any(
                    f.get("unit_kind") == unit_kind
                    for row in self.rows[key]
                    for f in row.cells
                )
            ]
        one({self.meta[k].get("dataset_id") or k for k in keys})
        return [r for k in keys for r in self.rows[k]]


class Plan:
    """One query over a uniquely identified dataset. Missing cells never become zeros."""

    def __init__(self, catalog, question):
        self.catalog = catalog
        self.book = catalog.book
        self.q = normalize_question(question)
        self.request = sorted(explicit_years(self.q, words=False))
        self.facts = {}
        self.notes = {}
        self.lines = []
        self.status = "verified"
        self.selection = ""
        self.bound_tables = set()
        self.provisional = set()
        self.year = None

    def has(self, pattern):
        return re.search(pattern, self.q) is not None

    def bind(self, pattern, *, unit_kind=None):
        self.rows = self.catalog.select(pattern, unit_kind=unit_kind)
        self.selection = self.rows[0].passage["table_id"]
        self.bound_tables.update(r.passage["table_id"] for r in self.rows)
        self.available = sorted({f["year"] for r in self.rows for f in r.cells})
        self.provisional = {
            f["year"] for r in self.rows for f in r.cells if self.catalog.provisional(f)
        }
        if not self.request:
            candidates = set(self.available) - self.provisional
            if not candidates:
                raise Unresolved
            self.request = [max(candidates)]
            self.add(
                f"لم تُحدّد سنة. استخدمت {self.request[0]}، أحدث سنة متاحة غير موسومة بأنها مبدئية."
            )
        self.year = self.request[-1]
        if self.year not in self.available:
            raise Unresolved
        self.years = [y for y in self.available if self.request[0] <= y <= self.year]
        return self.rows

    def find(self, pattern, year=None):
        return one(
            r
            for r in self.rows
            if r.matches(pattern)
            and any(f["year"] == (year or self.year) for f in r.cells)
        )

    def get(self, pattern, year=None, kind="currency"):
        return self.find(pattern, year).cell(year or self.year, kind)

    def add(self, text, *facts):
        self.lines.append(text)
        for f in facts:
            if (
                f["table_id"] not in self.bound_tables
                or self.book.annual_cells.get(f["id"]) is not f
            ):
                raise Unresolved
            self.facts[f["id"]] = dict(
                self.book.by_id[f["id"]]["metadata"], text=f["embedding_text"]
            )

    def cite(self, p):
        if self.catalog.citations.get(p["id"]) != (p["source_page"], p["citation"]):
            raise Unresolved
        self.notes[p["id"]] = dict(
            source_id=p["id"], source_page=p["source_page"], citation=p["citation"]
        )

    def chart(self, pattern):
        return [
            c
            for c in self.catalog.charts
            if re.search(pattern, normalize_for_search(c["title"]))
        ]

    def limitation(self, text):
        self.status = "limited"
        self.add(text)

    def reconcile(self, parts, published):
        same_unit([*parts, published])
        observed = total(parts)
        gap = abs(observed - val(published))
        report = f"مجموع البنود {number(observed)}، والإجمالي المنشور {published['value']} {published['unit']}."
        if gap:
            tolerance = (
                sum(
                    Decimal(1).scaleb(-len(f["value"].strip().partition(".")[2]))
                    for f in [*parts, published]
                )
                / 2
            )
            unit = published["unit"]
            report += f" الفارق {number(gap)} {unit}."
            if gap <= tolerance:
                report += (
                    f" بافتراض التقريب لأقرب خانة معروضة، يصل هامش الخطأ التراكمي إلى {number(tolerance)} {unit}،"
                    " لذا قد يعود الفرق للتقريب."
                )
            else:
                report += " يتجاوز الفارق هامش التقريب، والقيم غير متطابقة."
        self.add(report, *parts, published)

    def changes(self, name, first, last):
        same_unit([first, last])
        diff = val(last) - val(first)
        rate = pct(diff, val(first)) if val(first) > 0 else None
        msg = f"{name} من {first['value']} في {first['year']} إلى {last['value']} {last['unit']} في {last['year']}، التغير المحسوب {signed(diff)}"
        if rate:
            msg += f" ({'+' if diff > 0 else ''}{rate})"
        self.add(msg + ".", first, last)

    def finish(self):
        if not self.lines or not (self.facts or self.notes):
            raise Unresolved
        facts = list(self.facts.values())
        flagged = {
            f["year"]
            for f in facts
            if self.catalog.provisional(self.book.annual_cells[f["source_id"]])
        }
        if flagged and self.status == "verified":
            for year in sorted(flagged):
                self.lines.append(f"تتضمن النتائج بيانات مبدئية لعام {year}.")
        refs = _sources(self.book, [*facts, *self.notes.values()], [])
        answer = "\n".join(self.lines) + "\nالمصدر " + "\n".join(map(_citation, refs))
        return dict(
            answer=answer,
            answer_status=self.status,
            matching_cells=len(facts),
            facts=facts,
            sources=refs,
            analysis=None,
            suggestions=[],
            embedding=None,
            passages=[self.book.by_id[k] for k in self.notes if k in self.book.by_id],
            retrieval_method="statistical",
            **({"chapter": self.book.chapter.metadata} if self.book.chapter else {}),
            table_id=self.selection,
        )

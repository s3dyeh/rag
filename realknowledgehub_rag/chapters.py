"""Read-only chapter views of one published statistical book.

The physical page and document identifiers stay unchanged. Only the original
book is indexed. A view is used for query planning and evidence selection.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, replace
from functools import cached_property
from typing import TYPE_CHECKING

from realsoft_pdf import normalize_for_search

if TYPE_CHECKING:
    from .books import StatisticalBook

_MARKER = re.compile(
    r"^(?:القسم|section|الفصل|chapter|الباب)(?:\s+(?:section|chapter|القسم|الفصل))?"
    r"(?:\s+(?:\d{1,3}|[ivxlcdm]+|[a-z]+|[ء-ي]+))?$",
    re.I,
)
_NUMBERED = re.compile(
    r"^(?:section|chapter|الفصل|القسم|الباب)\s+\d{1,3}(?:\s|[.:-]|$)", re.I
)


@dataclass(frozen=True)
class Chapter:
    start: int
    stop: int
    title: str

    @property
    def metadata(self):
        return {
            "title": " ".join(self.title.split()),
            "start_page": self.start,
            "end_page": self.stop - 1,
        }

    def contains(self, page):
        return self.start <= page < self.stop

    @cached_property
    def names(self):
        names = []
        for part in re.split(r"[\n|]", self.title):
            part = _NUMBERED.sub("", part).strip(" .:-")
            key = normalize_for_search(part)
            if len(key) >= 4:
                names.append(key)
        return tuple(names)

    def matches(self, query):
        return any(
            re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", query)
            for name in self.names
        )


def dividers(passages):
    """Identify short standalone chapter/section covers, not table headings or TOCs."""
    pages = defaultdict(list)
    for p in passages:
        pages[p["source_page"]].append(p)
    for page, items in sorted(pages.items()):
        if len(items) > 8 or any("table_id" in p for p in items):
            continue
        lines = [s.strip() for p in items for s in p["text"].splitlines() if s.strip()]
        if not lines or sum(map(len, lines)) > 190:
            continue
        markers = [s for s in lines if _MARKER.fullmatch(s) or _NUMBERED.match(s)]
        if not markers or sum(bool(_NUMBERED.match(s)) for s in lines) > 2:
            continue
        labels = [
            s for s in lines if s not in markers and any(ch.isalpha() for ch in s)
        ]
        if not labels and not any(_NUMBERED.match(s) for s in markers):
            continue
        yield page, "\n".join(labels or markers)


class Chapters:
    def __init__(self, book: StatisticalBook):
        self.book = book
        passages = book._index.passages
        covers = list(dividers(passages))
        end = max((p["source_page"] for p in passages), default=0)
        end = max(end, book._index.document.get("total_pages") or 0) + 1
        self.sections = tuple(
            Chapter(page, covers[i + 1][0] if i + 1 < len(covers) else end, title)
            for i, (page, title) in enumerate(covers)
        )
        self._views = {}

    def containing(self, page):
        return next((c for c in self.sections if c.contains(page)), None)

    @cached_property
    def table_pages(self):
        return {
            p["table_id"]: p["source_page"]
            for p in self.book._index.passages
            if "table_id" in p
        }

    def anchored(self, pattern):
        sections = {
            self.containing(self.table_pages[tid])
            for tid in self.book.statistical_tables.tables(pattern)
        }
        if len(sections) == 1:
            return next(iter(sections))
        return None

    def view(self, section):
        if section is None:
            return self.book
        if section not in self._views:
            self._views[section] = self._project(section)
        return self._views[section]

    def _project(self, section):
        index = self.book._index

        def within(record):
            return section.contains(record["source_page"])

        passages = []
        for p in index.passages:
            if not within(p):
                continue
            if p.get("also_on"):
                p = dict(p, also_on=[v for v in p["also_on"] if within(v)])
            passages.append(p)
        pids = {p["id"] for p in passages}
        facts = [
            f
            for f in index.table_facts
            if within(f)
            and f["passage_id"] in pids
            and (not f.get("status_passage_id") or f["status_passage_id"] in pids)
        ]
        tids = {p["table_id"] for p in passages if "table_id" in p}
        tables = [t for t in index.tables if t["id"] in tids]
        charts = [c for c in index.document.get("chart_scopes", []) if within(c)]
        local = replace(
            index,
            document=dict(index.document, chart_scopes=charts),
            passages=passages,
            table_facts=facts,
            tables=tables,
        )
        ids = pids | {f["id"] for f in facts}
        items = []
        for item in self.book.content_list:
            meta = item["metadata"]
            if meta["source_id"] not in ids or not within(meta):
                continue
            if meta.get("also_on"):
                meta = dict(meta, also_on=[v for v in meta["also_on"] if within(v)])
                item = dict(item, metadata=meta)
            items.append(item)
        return replace(self.book, _index=local, content_list=items, chapter=section)

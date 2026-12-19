"""Resolve a question against row labels, their parents and nested column paths."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache

from realsoft_pdf import normalize_for_search

from .labels import _clean_label, _label_terms, _unit_key
from .periods import Period, cell_period, without_dates

# Inflections shared by all axes. Keep the entity, its workforce and its branches distinct.
_GROUPS = (
    "منشات منشاه establishments establishment",
    "مؤسسات مؤسسه enterprise institution institutions",
    "عامل عمال موظفين موظفون employees worker",
    "طلبه طلاب طالبه طالب دارسين دارسون students student",
    "مدارس مدرسه school schools مدرسي مدرسيه",
    "معلمين معلمون معلم teachers teacher",
    "فصول classrooms classes",
    "تعليم education",
    "مصروفات expenditures expenditure",
    "وزاره لوزاره ministry",
    "عالي higher",
    "خاص خاصه privat",
    "خريجون خريجين graduates graduating graduated",
    "مقيدون مقيدين مسجله",
    "مقبولون مقبولين enrollment enrolled admitted",
    "خارجي خارج بالخارج",
    "اجمالي اجمالا general grand both",
    "نشاط انشطه activity activities",
    "تخصص تخصصات specialization specializations",
    "درجه درجات",
    "حراره temperature temperatures",
    "رطوبه humidity",
    "متوسط average mean",
    "كميه كميات quantity quantities",
    "تراكميه تراكمي cumulative",
    "امطار للامطار rainfall rain",
    "سرعه speed",
    "رياح wind",
    "محطه محطات station stations",
    "قلعه قلاع castles castle",
    "حصن حصون forts fort",
    "اكاديميه اكاديمي academic",
    "الزامي اجباري compulsory",
    "خدمات خدمه service services",
    "شكل form description",
    "قانوني legal",
    "بث ارسال transmission",
    "ساعات hours",
    "اذاعه اذاعي radio",
    "تلفزيون تلفزيوني television",
    "برنامج برامج program programs",
    "عماني omanis",
    "اخبار اخباريه news",
    "مؤشرات indicators",
    "اناث انثي female females",
    "ذكور ذكر male males",
)
_WORDS = {w: g.split()[0] for g in _GROUPS for w in g.split()}
_STOP = set(
    "هو هي ضمن حجم under بلغ كانت كان بلغت مقدار تغير فرق مقارنه قارن خلال شهر العام الدراسي ورد what much how was were did is change difference between to month years year".split()
)
_TOTAL = "اجمالي"
_JOIN = re.compile(r"\b(?:في|ضمن|حسب|من|عند|in|at|under|by|of)\b")


@lru_cache(maxsize=16384)
def terms(text):
    text = without_dates(normalize_for_search(text))
    text = re.sub(r"\b(?:اعضاء|members of)\s+(?=الهيئه|الهيئة|staff)", "", text)
    text = re.sub(
        r"\b(?:special education|التربية الخاصة|التربيه الخاصه)\b", "special", text
    )
    text = re.sub(
        r"\b(?:على مستوى|علي مستوي|من الجنسين|of both sexes|newly|وحدها|عامي|العام الدراسي|school year|academic year)\b",
        " ",
        text,
    )
    text = re.sub(r"\b(?:لل|بال)(?=[ء-ي]{3})", "ال", text)
    return frozenset(_WORDS.get(w, w) for w in _label_terms(text) if w not in _STOP)


def _column(f):
    path = f.get("column_path") or [f.get("measure", "")]
    return tuple(t for level in path if (t := terms(_clean_label(level))))


@dataclass
class _Row:
    names: tuple
    parents: frozenset
    title: frozenset
    cells: dict
    monthly: bool

    def select(self, period, request, focus, excluded, q):
        columns = self.cells.get(period, ())
        if not columns:
            return
        if period.month > 0 and not q.comparison:
            from .periods import scope_matches

            columns = [(cell, path) for cell, path in columns if scope_matches(q.normalized, cell)]
            if not columns:
                return
        # Contrast only with siblings in this row and period. A heading shared
        # by the whole table cannot stand in for a missing leaf qualifier.
        keys = [frozenset().union(*path) for _, path in columns]
        union = frozenset().union(*keys)
        contrast = union.difference(frozenset.intersection(*keys))
        wanted = (request & contrast) - {_TOTAL}
        if self.monthly:
            # A category label such as "Other visitors" may repeat the
            # table's subject. Preserve explicitly requested subgroups.
            wanted -= self.title
        if not q.periods and (not wanted or not request - wanted - {_TOTAL}):
            # Leave unqualified totals to the annual resolver. It cross-checks
            # a repeated total against the unpartitioned annual series.
            return
        if focus & wanted:
            # Prioritize the requested quantity over the entity it belongs to,
            # but keep parent qualifiers in a genuinely nested path.
            peers = focus & wanted
            nested = set().union(*(k for k in keys if k & peers))
            wanted = peers | (wanted & nested)
        for (cell, path), key in zip(columns, keys):
            if excluded and (not excluded <= contrast or key & excluded or not wanted):
                continue
            if not q.accepts(cell) or not wanted <= key:
                continue
            leaf_total = bool(path and _TOTAL in path[-1])
            if len(columns) > 1 and not wanted and not leaf_total:
                continue
            for name in self.names:
                if not name and not self.monthly:
                    continue
                available = name | self.parents | self.title | key
                missing = request - available
                if missing - ({_TOTAL} if leaf_total or not contrast else set()):
                    continue
                # A row must be named explicitly, not inferred just because
                # some of the words occur in the caption.
                if not name <= request:
                    continue
                if not (request & (name | key | self.title)):
                    continue
                local = self.parents - self.title - name
                if _TOTAL in request and local and not local & request:
                    continue
                score = (
                    len(focus & key),
                    len((key - self.title) & request),
                    int(not (local - request)),
                    len(local & request),
                    len(self.parents & request),
                    len(name & request),
                    int(leaf_total),
                )
                yield score, cell, path


class Grid:
    """In-memory view over released facts only. Never modify the embedding records."""

    def __init__(self, catalog):
        self.index = defaultdict(list)
        page_tables = defaultdict(set)
        notes = defaultdict(list)
        for p in catalog.passages.values():
            if "table_id" in p:
                page_tables[p["source_page"]].add(p["table_id"])
            elif p.get("role") == "caption" or re.fullmatch(r"\s*\d{4}\s*", p["text"]):
                notes[p["source_page"]].append(p["text"])
        grouped = defaultdict(list)
        monthly_rows = {}
        for f in catalog.book.numeric_cells.values():
            grouped[f["passage_id"]].append(f)
        for cells in grouped.values():
            f = cells[0]
            title = catalog.titles[f["table_id"]]
            if len(page_tables[f["source_page"]]) == 1:
                title = " ".join([title, *notes[f["source_page"]]])
            labels = [
                _clean_label(f[k]) for k in ("subject_ar", "subject_en") if f.get(k)
            ]
            name = " ".join(labels)
            groups = defaultdict(list)
            for cell in cells:
                if period := cell_period(cell, title, name):
                    groups[period].append((cell, _column(cell)))
            if not any(p.month or len(cols) > 1 for p, cols in groups.items()):
                continue
            parents = terms(
                " ".join(_clean_label(h["value"]) for h in f.get("section_labels", ()))
            )
            names = {terms(s) for s in labels}
            # A hierarchical row can be qualified by its terminal item, but
            # never drop a prefix to choose between duplicate terminal items.
            if monthly := any(k.month > 0 for k in groups):
                names.update(terms(s.rsplit("/", 1)[-1]) for s in labels if "/" in s)
            names = tuple(names)
            if monthly and not any(names):
                # Month names can run down the rows instead of across the columns.
                # Keep any duplicates so that ties remain visible at selection.
                identity = f["table_id"], parents
                if identity in monthly_rows:
                    prior = monthly_rows[identity]
                    for period, cols in groups.items():
                        if period not in prior.cells:
                            self.index[period, None].append(prior)
                        prior.cells[period].extend(cols)
                    continue
            row = _Row(names, parents, terms(title), groups, monthly)
            if monthly and not any(names):
                monthly_rows[identity] = row
            for period in groups:
                for token in {min(name) if name else None for name in names}:
                    self.index[period, token].append(row)

    def resolve(self, q):
        periods = q.periods or tuple(Period(y) for y in q.years)
        if not periods or q.issue or q.steps or q.pair or q.anchor_book or q.window:
            return ()
        if not (q.series_request or len(periods) == 1 and not q.operation):
            return ()
        if q.units and not q.comparison and q.units != {"percent"}:
            return ()
        text = q.normalized
        if q.series_request:
            text = re.sub(
                r"\b(?:اعرض|عرض|حتى|show|list|through|until|average|sum|مجموع|المجموع)\b",
                " ",
                text,
            )
        if q.comparison:
            text = re.sub(
                r"\b(?:ال)?(?:تغير|فرق|مقارنة|نمو|growth|compare|change|difference)\b",
                " ",
                text,
            )
        excluded = frozenset()
        if exclusion := re.search(
            r"\b(?:دون|باستثناء|excluding|except)\s+(.+?)(?=\s+(?:في|عام|in|at)\b|$)",
            text,
        ):
            excluded = terms(exclusion[1])
            text = text[: exclusion.start()] + text[exclusion.end() :]
        request = terms(text)
        if not request or len(request) < 2 and not q.periods:
            return ()
        parts = [t for s in _JOIN.split(text) if (t := terms(s))]
        focus = parts[0] if parts else request
        partial = q.operation == "series" and not q.periods
        rows = {
            id(r): r
            for p in (periods if partial else periods[:1])
            for term in (*request, None)
            for r in self.index.get((p, term), ())
        }
        candidates = {}
        for row in rows.values():
            selections = []
            targets = [p for p in periods if not partial or p in row.cells]
            for period in targets:
                choices = list(row.select(period, request, focus, excluded, q))
                if not choices:
                    break
                best = max(s for s, _, _ in choices)
                winners = {
                    c["id"]: (c, path) for score, c, path in choices if score == best
                }
                if len(winners) != 1:
                    break
                cell, path = next(iter(winners.values()))
                selections.append((best, cell, path))
            if len(selections) != len(targets):
                continue
            if (
                len({_unit_key(c) for _, c, _ in selections}) > 1
                or len({path for _, _, path in selections}) > 1
            ):
                continue
            ids = tuple(c["id"] for _, c, _ in selections)
            candidates[ids] = (
                min(score for score, _, _ in selections),
                selections[0][1]["table_id"],
            )
        # A more deeply nested column is not evidence that its table
        # represents a different population requested by the user.
        if len({tid for _, tid in candidates.values()}) > 1:
            return None
        best = max(candidates.values(), default=None)
        winners = [k for k, v in candidates.items() if v == best]
        if len(winners) > 1:
            return None
        return winners[0] if winners else ()

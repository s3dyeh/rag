"""Small session-scoped references to verified annual observations."""

import re
from dataclasses import dataclass, replace

from .books import StatisticalBook, observation_name, subject_name
from .dimensions import coordinates, country_request, sibling_ids
from .language import normalize_question, starts_with_and
from .query import Question, bind_comparison, explicit_years, interpret

_RELATIVE = re.compile(
    r"(?:كم )?(?:في )?(?:(?:سنة|العام|عام) )?(?:(?:اللي|التي|الذي) )?"
    r"(قبلها?|بعدها?|السابق[ةه]?|التالي[ةه]?)[?.! ]*"
)


@dataclass(frozen=True)
class Focus:
    collection: tuple[str, ...]
    doc_id: str
    fact_ids: tuple[str, ...]

    @property
    def fact_id(self):
        return self.fact_ids[-1]


@dataclass
class Conversation:
    """One per chat/CLI session. No answers, values, or chat transcript are cached."""

    focus: Focus | None = None

    def clear(self):
        self.focus = None

    def resolve(self, books: list[StatisticalBook], text: str) -> Question:
        q = interpret(text)
        if q.steps:
            return replace(
                q,
                steps=tuple(
                    self._resolve(books, step, compound=True) for step in q.steps
                ),
            )
        return self._resolve(books, q)

    def _resolve(self, books, q, *, compound=False):
        previous = self.focus
        if previous and previous.collection != tuple(b.doc_id for b in books):
            self.clear()
            previous = None

        relative = _RELATIVE.fullmatch(q.normalized)
        if not previous:
            return replace(q, issue="missing_subject") if relative else q
        book = next(b for b in books if b.doc_id == previous.doc_id)
        if not all(uid in book.annual_cells for uid in previous.fact_ids):
            self.clear()
            return q
        cells = [book.annual_cells[uid] for uid in previous.fact_ids]
        anchor = cells[-1]
        if q.operands:
            return q if q.years else replace(q, years=(anchor["year"],))
        recent = tuple(dict.fromkeys(cell["year"] for cell in cells))
        stated = explicit_years(q.normalized)
        years = stated
        if (
            compound
            and q.issue == "specify_years"
            and q.operation == "growth"
            and not stated
        ):
            return _expanded(q, f"{q.normalized.strip(' ?')} {anchor['year']}")
        if relative:
            offset = -1 if relative[1].startswith(("قبل", "السابق")) else 1
            years = (anchor["year"] + offset,)
        elif q.issue != "missing_subject":
            if not q.issue and not q.operation:
                return _named_followup(book, anchor, q)
            return q

        if not (years or q.operation):
            return q
        label = subject_name(anchor)
        if (
            q.operation
            and q.operation != "rank"
            and (
                not stated
                or (len(cells) == 2 and stated == recent and len(stated) == 1)
            )
        ):
            resolved = _compare_recent(book, cells, q)
            if resolved is not None:
                return resolved
        if not years and q.operation != "rank":
            years = recent
        period = " و ".join(map(str, years))
        if q.operation:
            # Preserve the user's operation and range syntax in the completed query.
            prompt = q.normalized.strip(" ?.!")
            if q.comparison and len(stated) == 1:
                if stated[-1] == anchor["year"]:
                    return replace(q, issue="specify_years")
                prompt += " و " + str(anchor["year"])
            elif not stated:
                prompt += " " + period
            expanded = f"{prompt.strip()} {label}"
        else:
            expanded = f"{'قارن ' if len(years) > 1 else ''}{label} {period}"
        return replace(
            _expanded(q, expanded),
            **({"operation": "shares"} if q.operation == "shares" else {}),
            axis="year" if q.comparison or len(years) > 1 else "",
            anchor_book=book.doc_id,
            series=book.series_ids(previous.fact_id),
        )

    def remember(self, books, selected, hits):
        """Advance only on a unique cell or an unambiguous, same-book calculation."""
        analysis = hits.get("analysis") or {}
        if analysis.get("reason") == "missing_period":
            return
        current = self.focus
        self.clear()
        if (
            hits.get("graph", {}).get("conflicts")
            or analysis.get("reason")
            or hits["suggestions"]
        ):
            return
        if analysis.get("operation") == "multi":
            parts = analysis["results"]
            if any(step.get("reason") for step in parts) or any(
                {r["fact_id"] for r in step["rows"]}
                != {r["fact_id"] for r in analysis["rows"]}
                for step in parts
            ):
                return
        if analysis.get("rows"):
            if (
                analysis.get("review_ids")
                or (
                    analysis.get("operation") == "rank"
                    and analysis.get("axis") == "year"
                )
                or len(analysis["rows"]) != 2
            ):
                return
            rows = analysis["rows"]
            if analysis.get("operation") == "rank":
                # The table is sorted by rank. Pronouns follow the original question order.
                rows = sorted(rows, key=lambda row: row["member_id"])
            ids = tuple(row["fact_id"] for row in rows)
        elif hits["matching_cells"] == 1 and hits["facts"]:
            fid = hits["facts"][0]["source_id"]
            ids = (fid,)
            if current and current.doc_id == selected.doc_id and current.fact_id != fid:
                ids = (current.fact_id, fid)
        else:
            return
        if any(not subject_name(selected.annual_cells.get(uid, {})) for uid in ids):
            return
        self.focus = Focus(tuple(b.doc_id for b in books), selected.doc_id, ids)


def _named_followup(book, anchor, q):
    """A new name may change the indicator or country, never both implicitly."""
    code = country_request(q.subject)
    carry = not q.years and starts_with_and(q.original)
    if (code or carry) and coordinates(anchor)[0]:
        if len(q.years) > 1:
            return replace(q, issue="specify_years")
        year = q.years[0] if q.years else anchor["year"]
        ids = sibling_ids(
            book, anchor, year, country=code, indicator=None if code else q.subject
        )
        if len(ids) > 1:
            return replace(q, issue="ambiguous")
        if ids:
            (uid,) = ids
            full = f"{observation_name(book.annual_cells[uid])} {year}"
            return replace(
                q,
                resolved=full,
                normalized=normalize_question(full),
                years=(year,),
                anchor_book=book.doc_id,
                series=ids,
            )
        if code:
            return replace(q, issue="missing_period", anchor_book=book.doc_id)
    if carry and book.has_subject(q.subject):
        return _expanded(q, f"{q.subject} {anchor['year']}")
    return q


def _compare_recent(book, cells, q):
    """Leave chronological comparisons to the existing annual query pipeline."""
    if len(cells) < 2:
        if q.operation in {"compare", "subtract", "divide"} or "بينهم" in q.normalized:
            return replace(q, issue="missing_pair")
        return None
    return bind_comparison(book, cells, q)


def _expanded(q, text):
    """Feed the complete question through the normal statistical safeguards."""
    return replace(interpret(text), original=q.original, resolved=text)

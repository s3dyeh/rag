"""Plan related arithmetic clauses and keep one ordered set of source cells."""

import re
from dataclasses import replace

from realsoft_pdf import normalize_for_search

from .language import spelling_key

# Split only before an operation. The conjunction in والواردات or و٢٠٢٤
# belongs to the operands of the current clause.
_LINK = re.compile(r"(?:\s*[,;،؛؟?]\s*|\s+)(?:ثم\s+|و?بعدين\s+|و\s*|and\s+|then\s+)?")
SHARE_WORDS = r"(?:ال)?(?:نسب[ةه]?|حص[ةه]|حصص|نصيب|مساهم[ةه])"
_TOTAL = r"(?:من|في)\s+(?:ال)?(?:مجموع|اجمالي)"
_SHARES = re.compile(
    rf"{SHARE_WORDS}(?:\s+(?:(?:ال)?مئوي[ةه]|مساهم[ةه]))?\s+ل?كل\s+"
    r"(?:(?:واحد[ةه]?|وحد[ةه])(?:\s+منه?ما?)?|منهما|منهم|مؤشر|دولة|طرف|قيمة|سنة)"
    rf"(?:\s+{_TOTAL})?|(?:نسبتهم|حصتهم)ا?\s+{_TOTAL}"
)
_RECENT = re.compile(
    r"\bل?اخر\s+(ثلاثة?|اربع[ةه]?|خمس[ةه]?|عشر[ةه]?|\d{1,2})\s+(?:سنوات|سنين)\b"
)
_COUNTS = {"ثلاث": 3, "اربع": 4, "خمس": 5, "عشر": 10}


def split_clauses(text, operations):
    """Match the vocabulary of the single-question parser, including attached و."""
    text = " ".join(normalize_for_search(text).split())
    if not text:
        return []
    parts = []
    start = 0
    for link in _LINK.finditer(text):
        # A whitespace boundary alone is not a request for a second action.
        if not link[0].strip():
            continue
        rest = text[link.end() :]
        if not rest or not operations.match(rest):
            continue
        part = text[start : link.start()].strip(" ,?;")
        if not part or not operations.search(part):
            continue
        parts.append(part)
        start = link.end()
    if not parts:
        return []
    parts.append(text[start:].strip(" ,?;"))
    return parts


def plan(parts, parse, years_of):
    """Share only an unambiguous subject and period within the current utterance."""
    periods = {years: p for p in parts if (years := years_of(p))}
    shared = ""
    if len(periods) == 1:
        ((years, span),) = periods.items()
        sep = " الى " if re.search(r"\b(?:لين|الى|حتى|to)\b|[-–]", span) else " و "
        shared = sep.join(map(str, years))
    recent = {m[1] for p in parts if (m := _RECENT.search(p))}
    window = 0
    if recent:
        if periods or len(recent) != 1:
            return ()
        token = next(iter(recent))
        window = int(token) if token.isdigit() else _COUNTS[token.rstrip("ةه")]
        if window < 2:
            return ()

    steps = []
    for part in parts:
        text = _RECENT.sub(" ", part)
        if shared and not years_of(text):
            text += " " + shared
        shares = _SHARES.search(text)
        if shares:
            text = _SHARES.sub("مجموع", text)
        # Gulf possessive forms refer to the already named series.
        text = re.sub(
            r"\b(نمو|ارتفاع|انخفاض|تراجع|تغير|هبوط|فرق)(?:ها|هما|هم|ه)\b", r"\1", text
        )
        q = parse(text)
        if not q.operation:
            return ()
        if shares:
            q = replace(q, operation="shares")
        if window:
            q = replace(
                q, window=window, issue="" if q.issue == "specify_years" else q.issue
            )
        if (
            q.operation == "ratio"
            and q.operands
            and q.operands[-1] in {"المجموع", "الاجمالي", "مجموع", "اجمالي"}
        ):
            # "نسبة الواردات من المجموع" names a member of the preceding pair.
            base = next((s for s in reversed(steps) if s.operands), None)
            target = spelling_key(q.operands[0])
            names = [spelling_key(side) for side in base.operands] if base else []
            if names.count(target) != 1 or (q.years and base.years != q.years):
                q = replace(q, issue="denominator")
            else:
                sides = base.operands if names[0] == target else base.operands[::-1]
                q = replace(q, operation="share", operands=sides, years=base.years)
        steps.append(replace(q, original=part, resolved=text))

    named = [
        i
        for i, q in enumerate(steps)
        if q.issue != "missing_subject" and (q.operands or q.subject)
    ]
    for i, q in enumerate(steps):
        if q.issue != "missing_subject" or not named:
            continue
        j = max((k for k in named if k < i), default=named[0])
        base = steps[j]
        if not base.operands and len({steps[k].subject for k in named}) > 1:
            # "Between them" after two independent trends could refer to
            # either their values or their rates. Do not guess the baseline.
            steps[i] = replace(q, issue="multiple_dimensions")
        elif base.operands:
            steps[i] = replace(
                q,
                issue="",
                operands=base.operands,
                subject=base.subject,
                years=years_of(q.normalized) or years_of(base.normalized),
            )
        else:
            # Parse the completed clause to keep normal range, ranking and growth semantics.
            complete = parse(f"{q.normalized} {base.subject}")
            steps[i] = replace(
                complete,
                original=q.original,
                operation=q.operation,
                window=window,
                issue=""
                if window and complete.issue == "specify_years"
                else complete.issue,
            )
    return tuple(steps)


def combine(results):
    """Expose per-operation evidence and a deduplicated projection for graph and UI."""
    rows, evidence, approvals = {}, {}, set()
    for result in results:
        for row in result.get("rows", ()):
            key = row.get("book", {}).get("doc_id"), row["fact_id"]
            rows.setdefault(key, row)
        for cell in result.get("evidence", ()):
            evidence[cell["book"]["doc_id"], cell["source_id"]] = cell
        approvals.update(result.get("review_ids", ()))
    out = {"operation": "multi", "results": results, "rows": list(rows.values())}
    if approvals:
        out.update(review_ids=sorted(approvals), evidence=list(evidence.values()))
    if any(r.get("reason") == "conflict" for r in results):
        out["reason"] = "conflict"
    return out

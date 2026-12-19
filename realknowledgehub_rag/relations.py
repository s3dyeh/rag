"""Read a labelled textual association from one released row."""

import re
from realsoft_pdf import normalize_for_search


_AFFILIATION = (
    re.compile(
        r"(?:الي|الى|ل)?\s*اي (?P<field>\w+) (?:ينتمي|تنتمي|يتبع|تتبع) (?P<key>.+)"
    ),
    re.compile(
        r"(?P<key>.+?) (?:يتبع|تتبع|ينتمي|تنتمي) (?:الي |الى |ل)?اي (?P<field>\w+)"
    ),
    re.compile(r"(?:which|what) (?P<field>\w+) does (?P<key>.+?) belong to"),
)


def related_field(catalog, question):
    """Look up a unique textual field in a labelled row, never an adjacent line."""
    text = question.normalized.strip(" .؟?")
    match = next((m for p in _AFFILIATION if (m := p.fullmatch(text))), None)
    if not match:
        return None

    def key(s):
        return re.sub(r"\bال(?=[ء-ي]{3})", "", normalize_for_search(s)).replace(
            "ة", "ه"
        )

    target = key(match["field"])
    query = key(match["key"])
    found = []
    for p in catalog.passages.values():
        if (
            "table_id" not in p
            or " | " not in p["text"]
            or (p.get("confidence") is not None and p["confidence"] < 0.8)
            or query.split()[-1] not in key(p["text"])
        ):
            continue
        fields = []
        for part in p["text"].split(" | "):
            label, sep, value = part.partition(":")
            if sep:
                fields.append(
                    ([key(s.strip()) for s in label.splitlines()], value.strip())
                )
        targets = [v for names, v in fields if target in names]
        if len(targets) != 1 or not targets[0]:
            continue
        for names, v in fields:
            if target in names:
                continue
            value = key(v)
            if not value or "\n" in v:
                continue
            prefix = query.removesuffix(value).strip()
            if query != value and not (
                query.endswith(" " + value)
                and any(
                    prefix == s or prefix.endswith("ه") and prefix[:-1] + "ات" == s
                    for s in names
                )
            ):
                continue
            found.append((p, targets[0]))
            break
    if len(found) != 1:
        return None
    p, value = found[0]
    metadata = dict(
        source_id=p["id"],
        source_page=p["source_page"],
        citation=p["citation"],
        table_ref=catalog.meta[p["table_id"]]["ref"],
        kind="table",
    )
    return {"text": value, "metadata": metadata}

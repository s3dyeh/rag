"""Validate untrusted JSON before preparing a statistical book."""

import json
from pathlib import Path

INVALID = "الملف غير صالح. اختر ملف pre_ingestion بصيغة JSON صادرًا عن S3dyeh PDF."
MAX_BYTES = 128 * 1024 * 1024


def _check(ok):
    if not ok:
        raise ValueError(INVALID)


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _unique(pairs):
    obj = dict(pairs)
    _check(len(obj) == len(pairs))
    return obj


def _reject_number(value):
    raise ValueError(INVALID)


def _records(data, name, pages, *, parents=None):
    rows = data.get(name)
    _check(isinstance(rows, list))
    seen = {}
    for row in rows:
        _check(isinstance(row, dict))
        key, page = row.get("id"), row.get("source_page")
        _check(_text(key) and key not in seen)
        # Detailed legacy exports give nonnumeric cells their page through the
        # row passage. Numeric observations must still carry their own page.
        if (
            parents is not None
            and "source_page" not in row
            and "numeric_value" not in row
        ):
            parent = parents.get(row.get("passage_id"))
            page = parent.get("source_page") if parent else None
        _check(type(page) is int and page in pages)
        seen[key] = row
    return seen


def validate_header(data):
    _check(
        isinstance(data, dict)
        and data.get("schema") == "realsoft.pre_ingestion"
        and data.get("schema_version") == "1.0"
    )


def validate_export(data):
    validate_header(data)
    doc = data.get("document")
    _check(isinstance(doc, dict) and _text(doc.get("id")))
    _check(data.get("profile", "full") in ("full", "retrieval"))
    total = doc.get("total_pages")
    _check(type(total) is int and total > 0 and isinstance(doc.get("usage", {}), dict))
    _check(isinstance(doc.get("title", ""), str))
    # Selected pages and split sheets can have source numbers beyond the export length.
    spans = doc.get("page_sources", [])
    _check(
        isinstance(spans, list)
        and all(
            isinstance(span, (tuple, list))
            and len(span) == 3
            and type(span[0]) is int
            and span[0] > 0
            for span in spans
        )
    )
    pages = {span[0] for span in spans} if spans else range(1, total + 1)
    tables = _records(data, "tables", pages)
    passages = _records(data, "passages", pages)
    facts = _records(
        data,
        "table_facts",
        pages,
        parents=passages if data.get("profile") != "retrieval" else None,
    )
    _check(passages and not passages.keys() & facts.keys())
    for table in tables.values():
        _check(isinstance(table.get("retrieval_metadata", {}), dict))
    for passage in passages.values():
        _check(
            _text(passage.get("role"))
            and "citation" in passage
            and isinstance(passage.get("text"), str)
        )
        if "table_id" in passage:
            _check(passage["table_id"] in tables)
        else:
            _check(passage["text"].strip() or passage.get("context_only"))
    for fact in facts.values():
        row = passages.get(fact.get("passage_id"))
        _check(
            row
            and fact.get("table_id") in tables
            and row.get("table_id") == fact["table_id"]
            and row.get("row") == fact.get("row")
            and fact.get("source_page", row["source_page"]) == row["source_page"]
        )
        _check(
            all(type(fact.get(k)) is int and fact[k] >= 0 for k in ("row", "column"))
        )
        _check("value" in fact)
    for name, keys in (
        ("analytics", ("observations",)),
        ("knowledge_graph", ("nodes", "edges")),
    ):
        obj = data.get(name, {})
        _check(
            isinstance(obj, dict)
            and all(isinstance(obj.get(k, []), list) for k in keys)
        )


def read_export(path: Path):
    _check(
        path.suffix.lower() == ".json"
        and path.is_file()
        and 0 < path.stat().st_size <= MAX_BYTES
    )
    return parse_export(path.read_bytes())


def parse_export(raw):
    try:
        data = json.loads(raw, object_pairs_hook=_unique, parse_constant=_reject_number)
        validate_export(data)
        return data
    except (ValueError, KeyError, TypeError, RecursionError) as exc:
        raise ValueError(INVALID) from exc

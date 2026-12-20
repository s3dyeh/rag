"""S3dyeh PDF ingestion and released statistical evidence for RAG."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass, field, replace
from functools import cached_property
from hashlib import sha256
from pathlib import Path
from typing import Any

from lightrag.utils import sanitize_text_for_encoding
from s3dyeh import (
    ParseResult,
    PreIngestionDocument,
    normalize_for_search,
    parse,
)
from s3dyeh.retrieval import chart_scopes, release
from s3dyeh.runtime import load_pdf_runtime, use_pdf_runtime

from . import provider
from .chapters import Chapter, Chapters
from .exports import read_export, validate_header
from .index import insert_book
from .language import search_terms, spelling_key

Record = dict[str, Any]
PDF_CONFIG = Path(__file__).resolve().parents[1] / "pdf.config.json"


def pdf_reader(config: Path | None):
    with use_pdf_runtime(config):
        runtime = load_pdf_runtime()
    if not runtime.vllm_enabled:
        return None
    key = provider.api_key if runtime.key_env == "OPENAI_API_KEY" else None
    return runtime.model_reader(api_key=key, page_context=True)


def parse_pdf(
    path: Path,
    *,
    config: Path | None = None,
    pages: str = "",
    method: str = "auto",
) -> ParseResult:
    if config is None and PDF_CONFIG.is_file():
        config = PDF_CONFIG
    reader = pdf_reader(config)
    options = (
        {"vllm": reader, "batch_size": 5}
        if reader is not None
        else {}
    )
    return parse(
        path,
        config=config,
        page_range=pages,
        ocr_mode=method,
        preserve_styles=True,
        split_long_pages=False,
        **options,
    )


def _line(*parts: str) -> str:
    """A source newline must never create an unintended LightRAG chunk boundary."""
    clean = (" ".join(sanitize_text_for_encoding(s).split()) for s in parts if s)
    return " · ".join(dict.fromkeys(s for s in clean if s))


def subject_name(cell: Record) -> str:
    """Use the published Arabic indicator when available."""
    return cell.get("subject_ar") or cell.get("subject_en") or ""


def observation_name(cell: Record, fallback: str = "") -> str:
    subject = subject_name(cell) or fallback
    measure = cell.get("measure")
    if measure and measure != subject:
        return " · ".join(filter(None, (subject, " ".join(measure.split()))))
    return subject


def label_key(value: Any) -> str:
    return " ".join(re.findall(r"[^\W_]+", normalize_for_search(str(value))))


@dataclass
class StatisticalBook:
    """Hold the exact cells separately from the approximate retrieval index."""

    source: str
    doc_id: str
    content_list: list[Record]
    _index: PreIngestionDocument
    chapter: Chapter | None = None
    visual_evidence_audit: Record = field(default_factory=dict)

    @cached_property
    def chapters(self) -> Chapters:
        return Chapters(self)

    @cached_property
    def statistical_tables(self):
        from .statistical import Catalog

        return Catalog(self)

    @property
    def usage(self) -> Record:
        return self._index.usage

    @property
    def title(self) -> str:
        # A bilingual front-matter heading can be mistaken for the book title.
        title = self._index.document.get("title") or ""
        if set(label_key(title).split()) <= {
            "preface",
            "foreword",
            "introduction",
            "مقدمة",
            "المقدمة",
            "تمهيد",
        }:
            return self.chapter.metadata["title"] if self.chapter else self.source
        return title

    @property
    def knowledge_graph(self) -> Record:
        return self._index.knowledge_graph

    @property
    def released_facts(self) -> list[Record]:
        return self._index.table_facts

    @property
    def text_reviews(self) -> list[Record]:
        return self._index.text_reviews

    @property
    def text_merge(self) -> list[Record]:
        return self._index.text_merge

    @cached_property
    def numeric_cells(self) -> dict[str, Record]:
        """Use the same blocked-observation filter for all period grains."""
        observations = self._index.analytics.get("observations", [])
        blocked = {o["fact_id"] for o in observations if o.get("issue")}
        return {
            f["id"]: f
            for f in self.released_facts
            if f.get("numeric_value") is not None and f["id"] not in blocked
        }

    @cached_property
    def annual_cells(self) -> dict[str, Record]:
        return {uid: f for uid, f in self.numeric_cells.items() if f.get("year")}

    @cached_property
    def graph_revision(self) -> str:
        # A corrected relation can change without changing a single embedding.
        return sha256(
            json.dumps(
                self.knowledge_graph, sort_keys=True, ensure_ascii=False
            ).encode()
        ).hexdigest()

    @property
    def reference(self) -> Record:
        return {"doc_id": self.doc_id, "title": self.title, "file": self.source}

    @cached_property
    def by_id(self) -> dict[str, Record]:
        return {item["metadata"]["source_id"]: item for item in self.content_list}

    @cached_property
    def by_text(self) -> dict[str, Record]:
        return {item["text"]: item for item in self.content_list}

    @classmethod
    def from_evidence(
        cls, evidence: PreIngestionDocument | Record, source: str
    ) -> StatisticalBook:
        data = (
            evidence.to_dict()
            if isinstance(evidence, PreIngestionDocument)
            else evidence
        )
        validate_header(data)
        document = data["document"]
        if document.get("extract_table_facts") is False and data["tables"]:
            raise ValueError("Re-export with extract_table_facts=True")
        text_audit = data.get("text_review_audit") or {}
        visual_audit = data.get("visual_evidence_audit") or {}
        if data.get("profile") != "retrieval":
            visual_audit = {
                "tables": data.get("tables", []),
                "figures": data.get("figures", []),
                "reviews": data.get("visual_reviews", []),
            }
            if not any(visual_audit.values()):
                visual_audit = {}
        # This read-only projection needs neither PDF bytes nor the original asset directory.
        index = PreIngestionDocument(
            document=dict(
                document,
                chart_scopes=data.get(
                    "chart_scopes", chart_scopes(data.get("figures", []))
                ),
            ),
            tables=[
                {
                    "id": t["id"],
                    "retrieval_metadata": {
                        k: v
                        for k, v in t.get("retrieval_metadata", {}).items()
                        if k in ("dataset_id", "title", "ref")
                    },
                }
                for t in data["tables"]
            ],
            _source=ParseResult([]),
            passages=data["passages"],
            table_facts=data["table_facts"],
            text_reviews=data.get("text_reviews", text_audit.get("reviews", [])),
            text_merge=text_audit.get("decisions", []),
            analytics=data.get("analytics", {}),
            knowledge_graph=data.get("knowledge_graph", {"nodes": [], "edges": []}),
        )
        refs = {
            t["id"]: t.get("retrieval_metadata", {}).get("ref") for t in data["tables"]
        }
        recovered_tables = {t["id"]: t["source_recovery"] for t in data["tables"] if t.get("source_recovery")}
        passages = release(
            index, data["tables"], compact=data.get("profile") == "retrieval"
        )
        by_row = defaultdict(list)
        for fact in index.table_facts:
            by_row[fact["passage_id"]].append(fact)
        items = []
        book_key = document["id"]
        title = document.get("title", "")

        def emit(p: Record, uid: str, text: str, **metadata: Any) -> None:
            page = p["source_page"]
            if type(page) is not int or page < 1:
                raise ValueError("Expected a one-based physical source page")
            # LightRAG hashes text globally, even for two books with identical cells.
            ref = sha256(f"{book_key}/{uid}".encode()).hexdigest()[:20]
            items.append(
                {
                    "type": "text",
                    "page_idx": page - 1,
                    "text": f"{text}\n[PDF {page} · ref {ref}]",
                    "metadata": {
                        "source_id": uid,
                        "source_page": page,
                        "citation": p["citation"],
                        "section_path": p["section_path"],
                        **metadata,
                    },
                }
            )

        for pid, p in passages.items():
            p = dict(
                p, section_path=[s for s in p.get("section_path", []) if s != title]
            )
            section = _line(*p["section_path"])
            if "table_id" in p:
                headings = {
                    _line(" ".join(h["value"] for h in f["section_labels"]))
                    for f in by_row[pid]
                    if f.get("section_labels")
                }
                context = _line(
                    *(
                        s
                        for s in p["retrieval_context"]
                        if s not in headings and s != title
                    )
                )
                codes = _line(
                    *(
                        " ".join([*label.get("column_path", []), label["value"]])
                        for label in p.get("identifiers", [])
                    )
                )
                for f in by_row[pid]:
                    ref = refs[f["table_id"]]
                    labels = _line(f["embedding_text"], f.get("embedding_text_en"))
                    # One observation per record, so a year cannot borrow a sibling value.
                    emit(
                        p,
                        f["id"],
                        _line(section, context, codes, labels),
                        kind="fact",
                        table_id=f["table_id"],
                        table_ref=ref,
                        **({"source_recovery": recovered_tables[f["table_id"]]} if f["table_id"] in recovered_tables else {}),
                        **{k: p[k] for k in ("identifiers",) if k in p},
                        **{
                            k: f[k]
                            for k in (
                                "row",
                                "column",
                                "year",
                                "value",
                                "numeric_value",
                                "normalized_value",
                                "subject_ar",
                                "subject_en",
                                "measure",
                                "unit",
                                "unit_kind",
                                "unit_ar",
                                "unit_en",
                                "indicator",
                                "period_label",
                                "audit_method",
                                "direction_check",
                                "currency",
                                "scale",
                                "data_status",
                                "status_passage_id",
                                "confidence",
                                "column_path",
                            )
                            if k in f
                        },
                    )
            elif not p.get("context_only"):
                emit(
                    p,
                    pid,
                    _line(section, p["text"]),
                    kind=p["role"],
                    **{k: p[k] for k in ("continuations", "also_on", "text_recovery", "bbox") if k in p and (k != "bbox" or p.get("text_recovery"))},
                )

        if not items:
            raise ValueError("No released statistical evidence to index")
        fingerprint = sha256(
            json.dumps(items, ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest()
        return cls(Path(source).name, "doc-" + fingerprint, items, index, visual_evidence_audit=visual_audit)

    @classmethod
    def read(
        cls,
        path: str | Path,
        *,
        config: Path | None = None,
        pages: str = "",
        method: str = "auto",
    ) -> StatisticalBook:
        path = Path(path)
        suffix = path.suffix.lower()
        if suffix != ".pdf" and pages:
            raise ValueError("Page selection is only supported for PDF input")
        if suffix == ".json":
            return cls.from_evidence(read_export(path), path.name)
        if suffix == ".zip":
            parsed = ParseResult.from_zip(path.read_bytes())
        elif suffix == ".pdf":
            parsed = parse_pdf(path, config=config, pages=pages, method=method)
        else:
            raise ValueError("Choose a PDF, S3dyeh parse ZIP or pre_ingestion.json")
        book = cls.from_evidence(parsed.pre_ingest(), path.name)
        if "elapsed_ms" in parsed.usage:
            book.usage["elapsed_ms"] = parsed.usage["elapsed_ms"]
        return book

    @cached_property
    def _spellings(self) -> dict[str, str]:
        labels = {f["subject_ar"] for f in self.released_facts if f.get("subject_ar")}
        names = defaultdict(set)
        for label in labels:
            key = label_key(label)
            names[spelling_key(key)].add(key)
        return {k: next(iter(v)) for k, v in names.items() if len(v) == 1}

    def resolve_subject(self, label: str) -> str:
        if not re.search("[ء-ي]", label):
            return label
        key = spelling_key(label)
        if key in self._spellings:
            return self._spellings[key]
        # A short trade heading can also occur in hundreds of captions. Only
        # expand it when the book has a single matching merchandise series.
        if key in {"صادرات", "واردات"}:
            # Match top-level headings only. A nested "- صادرات الكهرباء"
            # has a different unit and must not be selected as total exports.
            choices = {
                name for name in self._headings if name.startswith("ال" + key + " ")
            }
            if len(choices) == 1:
                (name,) = choices
                if spelling_key(name) == key + " سلعيه":
                    return name
        return label

    @cached_property
    def _headings(self) -> set[str]:
        return {
            label_key(f[name])
            for f in self.released_facts
            for name in ("subject_ar", "subject_en")
            if f.get(name)
        }

    def has_subject(self, label: str) -> bool:
        return self.resolve_subject(label) in self._headings

    def series_ids(self, anchor: str) -> frozenset[str]:
        """Follow the PDF's annual dimension across page breaks, keeping all other dimensions fixed."""
        source = self.annual_cells[anchor]
        label = subject_name(source)
        ids = {
            uid
            for uid, cell in self.annual_cells.items()
            if subject_name(cell) == label
        }
        groups = [
            {row["fact_id"] for row in group["rows"]}
            for group in self.annual_groups(ids, [], compare=False)
        ]
        matching = [group for group in groups if anchor in group]
        if len(matching) == 1:
            return frozenset(matching[0])
        # Older exports may only have series edges rather than annual analytics.
        related = {f["id"] for f in self.related_facts(anchor)}
        return frozenset({anchor} | (related & ids))

    @cached_property
    def _subject_postings(self):
        """Keep fallback candidate ordering identical to the original source scan."""
        postings = defaultdict(list)
        names = {}
        for position, (uid, item) in enumerate(self.by_id.items()):
            m = item["metadata"]
            if m["kind"] != "fact":
                continue
            for key in ("subject_ar", "subject_en"):
                label = m.get(key)
                if not label:
                    continue
                if label not in names:
                    names[label] = search_terms(label)
                if terms := names[label]:
                    postings[min(terms)].append((terms, position, uid))
        return postings

    def subject_matches(self, terms):
        matches = {
            (position, uid)
            for term in terms
            for name, position, uid in self._subject_postings.get(term, ())
            if name <= terms
        }
        return [uid for _, uid in sorted(matches)]

    @cached_property
    def _fact_search(self):
        from s3dyeh import evidence_search

        # Older PDF deployments still expose the same uncached search.
        factory = getattr(evidence_search, "FactSearch", None)
        return factory(self._index) if factory else self._index.search_facts

    def search_facts(self, query: str) -> list[Record]:
        from .periods import monthly_matches

        matches = self._fact_search(query)
        scoped = monthly_matches(query, self.numeric_cells.values())
        if scoped is None:
            from .periods import annual_matches

            return annual_matches(query, matches)
        if scoped:
            return scoped
        # Preserve caption-based matches only if they have the requested scope.
        from .periods import scope_matches

        return [f for f in matches if scope_matches(query, f)]

    @cached_property
    def prose(self) -> list[Record]:
        return [i for i in self.content_list if i["metadata"]["kind"] != "fact"]

    @cached_property
    def _prose_index(self) -> PreIngestionDocument:
        # A second search over numeric rows would only rediscover the selected cells.
        ids = {i["metadata"]["source_id"] for i in self.prose}
        return replace(
            self._index,
            table_facts=[],
            passages=[p for p in self._index.passages if p["id"] in ids],
        )

    def context_passages(self, query: str, limit: int) -> list[Record]:
        """Only return prose that passed the same checks as the vector index."""
        return [self.by_id[p["id"]] for p in self._prose_index.search(query)[:limit]]

    def annual_groups(
        self, ids: set[str], years: list[int], *, compare: bool
    ) -> list[Record]:
        """Compare only released cells along the annual axis with all other dimensions fixed."""
        analytics = self._index.analytics
        axes = {
            d["id"]
            for d in analytics.get("dimensions", [])
            if d["origin"] == "period:year"
        }
        metrics = {
            obs["measure_id"]
            for obs in analytics.get("observations", [])
            if obs["fact_id"] in ids
        }
        groups = []
        # A missing year means an incomplete series, not an invalid comparison request.
        members = defaultdict(set)
        for m in analytics.get("dimension_members", []):
            if m["dimension_id"] in axes:
                members[m["dimension_id"]].add(m["label"])
        labels = [str(year) for year in years]
        for metric in analytics.get("measures", []):
            annual = axes.intersection(metric["dimension_ids"])
            if metric["id"] not in metrics or len(annual) != 1:
                continue
            axis = annual.pop()
            if not members[axis].issuperset(labels):
                continue
            for group in self._index.compare(
                metric["id"],
                by=axis,
                filters={axis: labels} if labels else None,
                baseline=labels[0] if compare else None,
            ):
                rows = group["rows"]
                if labels and [r["label"] for r in rows] != labels:
                    continue
                if all(r["fact_id"] in ids for r in rows):
                    groups.append(group)
        return groups

    def related_facts(
        self, fact_id: str, relation: str = "same_series"
    ) -> list[Record]:
        return self._index.related_facts(fact_id, relation)

    def previous_year(self, fact_id: str) -> Record | None:
        earlier = self.related_facts(fact_id, "previous_year")
        if len(earlier) != 1:
            return None
        previous = earlier[0]
        result = {
            key: previous[key]
            for key in (
                "id",
                "year",
                "value",
                "normalized_value",
                "unit",
                "currency",
                "data_status",
                "source_page",
                "citation",
            )
            if key in previous
        }
        edge = next(
            e
            for e in self._index.knowledge_graph["edges"]
            if e["source"] == fact_id
            and e["type"] == "previous_year"
            and e["target"] == previous["id"]
        )
        if "normalized_change" in edge:
            result["normalized_change_to_current"] = edge["normalized_change"]
        return result

    async def insert(self, rag: Any, *, progress=None) -> str:
        """Store the exact PDF records in a native LightRAG workspace."""
        if self.chapter is not None:
            raise ValueError("Only a complete book can be persisted in its index")
        return await insert_book(rag, self, progress=progress)

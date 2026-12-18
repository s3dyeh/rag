"""A deterministic projection of released S3dyeh observations into LightRAG."""

import json
import re
from collections import defaultdict
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

from lightrag.kg.shared_storage import get_namespace_lock
from realsoft_pdf import normalize_for_search
from realsoft_pdf.resources import YEAR_PATTERN

from .books import label_key
from .matching import POLICY, IndicatorMatcher
from .reviews import LinkReviews

# The serialized pre_ingestion v1 contract also works with older PDF packages.
# Preserve direction explicitly because LightRAG's NetworkX store is undirected.
_CALCULATION = {"component": "total", "numerator": "ratio", "denominator": "ratio"}
_DIRECT = {"previous_year": ("previous_year", "next_year")}
_DIRECT.update({f"has_{part}": (part, parent) for part, parent in _CALCULATION.items()})
_HUBS = {
    "in_series": "same_series",
    "indicator": "same_indicator",
    "semantic": "semantic_indicator",
}
_GENERIC = {"total", "other", "others", "all", "اجمالي", "الاجمالي", "المجموع", "اخرى"}
_VERSION = "stats_graph_v1_"


def _digest(parts):
    return sha256(
        json.dumps(parts, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def _indicator(fact):
    """Bridge explicit labels only. Never use a common year or unit as a join."""
    if not fact.get("unit_kind") or not fact.get("year"):
        return
    unit = fact.get("currency") or fact.get("unit_en") or fact.get("unit")
    if not unit:
        return
    qualifiers = [
        label_key(fact.get(k, ""))
        for k in (
            "measure",
            "gender",
            "nationality",
            "age_group",
            "unit_kind",
            "currency",
            "scale",
        )
    ]
    headings = [
        label_key(v)
        for v in fact.get("column_path", [])
        if not re.fullmatch(rf"{YEAR_PATTERN}(?:\s*\(\d+\))?", normalize_for_search(v))
    ]
    names = tuple(
        label_key(fact.get(lang, "")) for lang in ("subject_ar", "subject_en")
    )
    names = tuple(s if s not in _GENERIC and not s.isdigit() else "" for s in names)
    if any(names):
        return names, (label_key(unit), tuple(qualifiers), tuple(headings))


class BookGraph:
    """The selected books form an immutable graph revision, separate from text indexes."""

    def __init__(self, books, *, semantic_links=False):
        self.books = {b.doc_id: b for b in books}
        self.semantic_links = semantic_links and len(self.books) > 1
        revisions = sorted((b.doc_id, b.graph_revision) for b in books)
        identity = (revisions, POLICY) if self.semantic_links else revisions
        self.workspace = _VERSION + _digest(identity)[:32]
        self.store = None

    async def _project(self):
        matcher = IndicatorMatcher() if self.semantic_links else None
        nodes, edges = {}, {}

        def node(uid, kind):
            nodes[uid] = {"entity_id": uid, "entity_type": kind}

        def link(src, dst, relation):
            # Preserve parallel relation types, including opposite directed links.
            pair = tuple(sorted((src, dst)))
            edges.setdefault(pair, set()).add((src == pair[0], relation))

        for book in self.books.values():
            prefix = book.doc_id + ":"
            node(book.doc_id, "document")
            facts = {f["id"]: f for f in book.released_facts}
            tables = {f["table_id"] for f in facts.values()}
            for tid in tables:
                node(prefix + tid, "table")
                link(prefix + tid, book.doc_id, "part_of")
            for fid, f in facts.items():
                uid = prefix + fid
                node(uid, "fact")
                link(uid, prefix + f["table_id"], "in_table")
                if profile := _indicator(f):
                    names, scope = profile
                    for lang, name in zip(
                        ("subject_ar", "subject_en"), names, strict=True
                    ):
                        if name:
                            hub = "indicator:" + _digest((lang, name, *scope))
                            node(hub, "indicator")
                            link(uid, hub, "indicator")
                    if matcher:
                        matcher.add(scope, book.doc_id, names, uid)
            # Only carry relationships whose evidence survived the PDF release checks.
            for edge in book.knowledge_graph["edges"]:
                src, dst, kind = edge["source"], edge["target"], edge["type"]
                if kind in _DIRECT and src in facts and dst in facts:
                    link(prefix + src, prefix + dst, kind)
                elif kind == "in_series" and src in facts:
                    node(prefix + dst, "series")
                    link(prefix + src, prefix + dst, kind)
                elif kind == "continues" and src in tables and dst in tables:
                    link(prefix + src, prefix + dst, kind)
        if matcher:
            folder = Path(self.store.global_config["working_dir"])
            async for left, right, score in matcher.matches(folder):
                # Pair-specific hubs prevent transitive synonym chains across editions.
                hub = "semantic:" + _digest(sorted(left + right))
                node(hub, "semantic_indicator")
                nodes[hub]["similarity"] = score
                for uid in left + right:
                    link(uid, hub, "semantic")
        # A completion marker allows a warm index to skip projection and disk writes.
        node(self.workspace, "collection")
        for doc in self.books:
            link(doc, self.workspace, "part_of")
        return list(nodes.items()), [
            (a, b, {"relations": json.dumps(sorted(kinds)), "weight": 1.0})
            for (a, b), kinds in edges.items()
        ]

    async def bind(self, store):
        self.store = store
        async with get_namespace_lock("statistical_import", workspace=store.workspace):
            if not await store.has_node(self.workspace):
                nodes, edges = await self._project()
                await store.upsert_nodes_batch(nodes)
                await store.upsert_edges_batch(edges)
                if not await store.index_done_callback():
                    raise RuntimeError("Could not persist the statistical graph")
            self.reviews = LinkReviews(
                store.global_config["working_dir"], self.books.values()
            )
            if self.semantic_links:
                await self.reviews.register(store)

    def _cell(self, uid):
        doc, fid = uid.split(":", 1)
        book = self.books[doc]
        return book, book.by_id[fid]["metadata"]

    async def _neighbors(self, seeds):
        for seed, adjacent in (
            await self.store.get_nodes_edges_batch(sorted(seeds))
        ).items():
            for _, target in adjacent:
                edge = await self.store.get_edge(seed, target)
                for forward, kind in json.loads(edge["relations"]):
                    if kind in _DIRECT:
                        direct, reverse = _DIRECT[kind]
                        yield (
                            seed,
                            target,
                            direct if forward == (seed < target) else reverse,
                        )
                    elif kind in _HUBS:
                        yield seed, target, _HUBS[kind]

    async def expand(self, book, cells, years, limit, reviews=None):
        """Follow typed links and at most one further calculation from a matched indicator."""
        seeds = {
            book.doc_id + ":" + c["source_id"] for c in cells if c["kind"] == "fact"
        }
        found = {}
        hubs = defaultdict(set)
        conflicts = set()

        if reviews is None:
            reviews = self.reviews.load()

        def offer(seed, target, relation, via=None, review=None):
            similarity = review["similarity"] if review else None
            if target in seeds:
                return
            origin = self._cell(seed)[1]
            other, cell = self._cell(target)
            if years and str(cell.get("year")) not in years:
                return
            cross = other.doc_id != book.doc_id
            if (
                not cross
                and book.chapter is not None
                and cell["source_id"] not in book.by_id
            ):
                return
            same_period = cell.get("year") == origin.get("year")
            semantic = relation == "semantic_indicator"
            if semantic and not cross:
                return
            if semantic or relation == "same_indicator":
                if not semantic and any(
                    origin.get(k)
                    and cell.get(k)
                    and label_key(origin[k]) != label_key(cell[k])
                    for k in ("subject_ar", "subject_en")
                ):
                    return
                if same_period and Decimal(cell["numeric_value"]) != Decimal(
                    origin["numeric_value"]
                ):
                    conflicts.add(target)
            priority = (
                target not in conflicts,
                not cross,
                not same_period,
                semantic,
                -(similarity or 0),
                via is not None,
                relation == "same_indicator",
                other.source,
                cell["source_page"],
                cell["row"],
                cell["column"],
                target,
            )
            if target not in found or priority < found[target][0]:
                found[target] = (
                    priority,
                    dict(
                        book=other.reference,
                        cell=cell,
                        relation=relation,
                        seed_id=origin["source_id"],
                        via=via,
                        conflict=target in conflicts,
                        **(
                            {
                                "similarity": similarity,
                                "review_id": review["id"],
                                "review_status": review["status"],
                            }
                            if review
                            else {}
                        ),
                    ),
                )

        async for seed, target, relation in self._neighbors(seeds):
            if relation in _HUBS.values():
                hubs[target, relation].add(seed)
            else:
                offer(seed, target, relation)

        for (hub, relation), origins in hubs.items():
            if relation == "semantic_indicator":
                # Decisions are applied below, including approved links in offline mode.
                continue
            for _, target in await self.store.get_node_edges(hub) or []:
                for seed in sorted(origins):
                    offer(seed, target, relation)

        for review in reviews.values():
            members = review["members"]
            if book.doc_id not in members or review["status"] == "rejected":
                continue
            origins = seeds.intersection(
                book.doc_id + ":" + fid for fid in members[book.doc_id]
            )
            if review["status"] != "approved":
                origins &= hubs.get((review["hub"], "semantic_indicator"), set())
            for seed in sorted(origins):
                for doc, ids in members.items():
                    if doc != book.doc_id:
                        for fid in ids:
                            offer(
                                seed,
                                doc + ":" + fid,
                                "semantic_indicator",
                                review=review,
                            )

        # E.g. a total in one yearbook can have a checked breakdown in another.
        # Never propagate across a conflicting edition or an unrelated period.
        bridges = {}
        for target, (_, item) in sorted(found.items(), key=lambda pair: pair[1][0]):
            seed = book.doc_id + ":" + item["seed_id"]
            if (
                item["relation"] == "same_indicator"
                and not item["conflict"]
                and item["cell"].get("year") == self._cell(seed)[1].get("year")
            ):
                bridges[target] = seed
                if len(bridges) == limit:
                    break
        async for via, target, relation in self._neighbors(bridges):
            if relation in _CALCULATION or relation in _CALCULATION.values():
                offer(
                    bridges[via], target, relation, via=self._cell(via)[1]["source_id"]
                )
        ordered = sorted(found.values(), key=lambda pair: pair[0])
        return {
            "books": len(self.books),
            "semantic_links": self.semantic_links,
            "conflicts": len(conflicts),
            "total_related": len(found),
            "related": [entry for _, entry in ordered[:limit]],
        }

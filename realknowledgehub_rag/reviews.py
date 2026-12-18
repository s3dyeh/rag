"""Local decisions about specific pairs of released statistical series."""

import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

STATES = {"pending": "بانتظار المراجعة", "approved": "معتمد", "rejected": "مرفوض"}


def review_cells(books, members):
    """Resolve saved identifiers against the currently selected, released evidence."""
    return [
        dict(books[doc].by_id[fid]["metadata"], book=books[doc].reference)
        for doc, ids in members.items()
        for fid in ids
    ]


def conflicting_years(cells):
    values = defaultdict(set)
    for cell in cells:
        values[cell["year"]].add(Decimal(cell["numeric_value"]))
    return sorted(y for y, distinct in values.items() if len(distinct) > 1)


def approved_series(books, links, book, ids, years):
    """Follow direct approvals only, anchored to the exact subject the user requested."""
    pairs = [
        r
        for r in links.values()
        if r["status"] == "approved"
        and ids.intersection(r["members"].get(book.doc_id, []))
    ]
    if not pairs:
        return None
    members = {}
    for pair in pairs:
        for doc, keys in pair["members"].items():
            if doc in members and members[doc] != set(keys):
                return {"reason": "ambiguous"}
            members[doc] = set(keys)
    if not ids <= members[book.doc_id]:
        return {"reason": "ambiguous"}
    # No implicit chaining or combining a pair explicitly rejected elsewhere.
    if any(
        r["status"] == "rejected"
        and all(members.get(doc) == set(keys) for doc, keys in r["members"].items())
        for r in links.values()
    ):
        return {"reason": "ambiguous"}
    chosen = {}
    for doc, keys in members.items():
        facts = books[doc].annual_cells
        selected = [
            fid
            for fid in keys
            if fid in facts and (not years or facts[fid]["year"] in years)
        ]
        if selected:
            chosen[doc] = sorted(selected, key=lambda fid: facts[fid]["year"])
    if len(chosen) < 2:
        return None
    cells = review_cells(books, chosen)
    cells.sort(
        key=lambda c: (
            c["year"],
            c["book"]["doc_id"] != book.doc_id,
            c["book"]["doc_id"],
        )
    )
    return {
        "evidence": cells,
        "review_ids": [
            p["id"]
            for p in pairs
            if chosen.keys() & (p["members"].keys() - {book.doc_id})
        ],
    }


class LinkReviews:
    """Keep the mutable review state separate from immutable LightRAG workspaces."""

    def __init__(self, folder, books):
        self.path = Path(folder) / "indicator_reviews.sqlite3"
        self.books = {b.doc_id: b for b in books}

    def _connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE IF NOT EXISTS links (
            id TEXT PRIMARY KEY, hub TEXT NOT NULL, first_doc TEXT NOT NULL,
            second_doc TEXT NOT NULL, members TEXT NOT NULL, similarity REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending', version INTEGER NOT NULL DEFAULT 0,
            updated TEXT DEFAULT NULL)""")
        db.execute("CREATE TABLE IF NOT EXISTS imported (workspace TEXT PRIMARY KEY)")
        return db

    def _identity(self, hub, docs):
        revisions = [(key, self.books[key].graph_revision) for key in sorted(docs)]
        return sha256(json.dumps([hub, revisions]).encode()).hexdigest()

    async def register(self, graph):
        """Also import proposals from pre-review GraphML indexes without re-embedding."""
        with closing(self._connect()) as db:
            if db.execute(
                "SELECT 1 FROM imported WHERE workspace=?", (graph.workspace,)
            ).fetchone():
                return
        records = []
        for hub in await graph.get_all_labels():
            if not hub.startswith("semantic:"):
                continue
            members = defaultdict(list)
            for _, uid in await graph.get_node_edges(hub):
                doc, fid = uid.split(":", 1)
                members[doc].append(fid)
            a, b = sorted(members)
            score = float((await graph.get_node(hub))["similarity"])
            records.append(
                (self._identity(hub, members), hub, a, b, json.dumps(members), score)
            )
        with closing(self._connect()) as db, db:
            db.executemany(
                """INSERT OR IGNORE INTO links
                (id, hub, first_doc, second_doc, members, similarity) VALUES(?,?,?,?,?,?)""",
                records,
            )
            db.execute("INSERT OR IGNORE INTO imported VALUES (?)", (graph.workspace,))

    def load(self):
        if len(self.books) < 2 or not self.path.exists():
            return {}
        result = {}
        with closing(self._connect()) as db:
            for row in db.execute("SELECT * FROM links ORDER BY id"):
                docs = (row["first_doc"], row["second_doc"])
                if (
                    not self.books.keys() >= set(docs)
                    or self._identity(row["hub"], docs) != row["id"]
                ):
                    continue
                members = json.loads(row["members"])
                if set(members) != set(docs) or any(
                    not ids or any(fid not in self.books[doc].by_id for fid in ids)
                    for doc, ids in members.items()
                ):
                    continue
                result[row["id"]] = dict(row, members=members)
        return result

    def decide(self, link_id, status, version):
        """Reject stale selections and competing edits from other browser tabs."""
        if status not in STATES or link_id not in self.load():
            raise ValueError("Unknown review selection")
        with closing(self._connect()) as db, db:
            updated = db.execute(
                """UPDATE links SET status=?, updated=CURRENT_TIMESTAMP,
                version=version+1 WHERE id=? AND version=?""",
                (status, link_id, version),
            )
            if not updated.rowcount:
                raise ValueError("Review changed. Reload the list.")

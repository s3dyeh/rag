"""Conservative, reciprocal matching of indicator names across statistical books."""

import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from hashlib import sha256
from itertools import combinations

import numpy as np

from . import embeddings

MIN_SIMILARITY = 0.72
MIN_MARGIN = 0.05
# Changes to the matching policy must invalidate graph edges, not cached vectors.
POLICY = (
    "semantic-v1",
    embeddings.MODEL,
    embeddings.DIMENSIONS,
    MIN_SIMILARITY,
    MIN_MARGIN,
)

# Similar contexts can produce very high cosine scores for opposite concepts.
_CONTRASTS = tuple(
    re.compile(rf"\b(?:{words})\b")
    for words in (
        r"exports?|exported|outbound|(?:ال)?صادرات|(?:ال)?مصدرة",
        r"imports?|imported|inbound|(?:ال)?واردات|(?:ال)?مستوردة",
        r"re exports?|reexports?|اعادة التصدير",
        r"non oil|non petroleum|غير النفطية|غير نفطية",
        r"oil|petroleum|(?:ال)?نفط(?:ية|ي)?",
        r"males?|men|(?:ال)?ذكور|(?:ال)?رجال",
        r"females?|women|(?:ال)?اناث|(?:ال)?نساء",
        r"net|صافي",
        r"gross|اجمالي|الاجمالي",
        r"unemployment|(?:ال)?بطالة",
        r"employment|(?:ال)?توظيف",
        r"urban|(?:ال)?حضر",
        r"rural|(?:ال)?ريف",
        r"births?|(?:ال)?مواليد",
        r"deaths?|(?:ال)?وفيات",
        r"constant|real|(?:ال)?ثابتة|(?:ال)?حقيقي",
        r"current|nominal|(?:ال)?جارية|(?:ال)?اسمي",
    )
)


def _guards(names):
    label = " ".join(names)
    return tuple(bool(p.search(label)) for p in _CONTRASTS), tuple(
        sorted(set(re.findall(r"\d+", label)))
    )


async def _vectors(folder, labels):
    """Cache normalized label vectors by model and text, without storing names or book data."""
    keys = {
        s: sha256(f"{embeddings.MODEL}/{embeddings.DIMENSIONS}/{s}".encode()).digest()
        for s in labels
    }
    with closing(sqlite3.connect(folder / "indicator_vectors.sqlite3")) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS vectors (id BLOB PRIMARY KEY, data BLOB NOT NULL)"
        )
        vectors = {}
        for label, key in keys.items():
            row = db.execute("SELECT data FROM vectors WHERE id=?", (key,)).fetchone()
            if row and len(row[0]) == 4 * embeddings.DIMENSIONS:
                v = np.frombuffer(row[0], dtype="<f4")
                if np.isfinite(v).all() and np.isclose(np.linalg.norm(v), 1, atol=1e-5):
                    vectors[label] = v
        missing = sorted(keys.keys() - vectors.keys())
        if missing:
            values = await embeddings.openai_embeddings()(missing)
            values = values / np.linalg.norm(values, axis=1, keepdims=True)
            with db:
                for label, vector in zip(missing, values, strict=True):
                    vectors[label] = vector
                    db.execute(
                        "INSERT OR REPLACE INTO vectors VALUES (?,?)",
                        (keys[label], vector.astype("<f4").tobytes()),
                    )
        return vectors


def _best(scores):
    """Accept only a clear best match in each row. Limit temporary matrix size."""
    best = scores.argmax(axis=1)
    first = scores[np.arange(len(scores)), best]
    if scores.shape[1] > 1:
        second = np.partition(scores, -2, axis=1)[:, -2]
        best[first - second < MIN_MARGIN] = -1
    return best


def _nearest(left, right):
    for offset in range(0, len(left), 256):
        scores = left[offset : offset + 256] @ right.T
        for row, col in enumerate(_best(scores)):
            if col >= 0 and scores[row, col] >= MIN_SIMILARITY:
                yield offset + row, (int(col), min(1.0, float(scores[row, col])))


class IndicatorMatcher:
    """One candidate per book, indicator and compatible dimensional scope, across all years."""

    def __init__(self):
        self.groups = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))

    def add(self, scope, doc_id, names, uid):
        self.groups[scope, _guards(names)][doc_id][names].append(uid)

    async def matches(self, folder):
        pairs = []
        labels = set()
        for group in self.groups.values():
            for left, right in combinations(group.values(), 2):
                # Reserve shared exact labels before considering alternatives.
                a, b = (
                    sorted(left.keys() - right.keys()),
                    sorted(right.keys() - left.keys()),
                )
                if not a or not b:
                    continue
                pairs.append((left, right, a, b))
                labels.update(s for names in a + b for s in names if s)
        if not labels:
            return
        vectors = await _vectors(folder, labels)

        def matrix(names):
            rows = np.stack([sum(vectors[s] for s in n if s) for n in names])
            return rows / np.maximum(np.linalg.norm(rows, axis=1, keepdims=True), 1e-8)

        for left, right, a, b in pairs:
            x, y = matrix(a), matrix(b)
            reverse = dict(_nearest(y, x))
            for i, (j, score) in _nearest(x, y):
                if j in reverse and reverse[j][0] == i:
                    yield left[a[i]], right[b[j]], score

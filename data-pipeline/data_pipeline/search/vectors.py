"""Local vector index for hybrid retrieval (retrieval plan, hybrid phase).

This is NOT a learned embedding model and it does not call any service. Each chunk becomes a
sparse, L2-normalised vector of hashed word unigrams and character trigrams (feature hashing with
crc32, so the same text always gives the same vector). It catches near-matches such as
"refunded"/"refund" or "shipment"/"shipped" that exact keyword search misses. It is a stand-in for a
vector database, which the brief allows as a dependency; it is declared as such in the release notes.

Storage: search_vectors(doc_id, vec). Written in the same transaction as the FTS index, so the two
indexes always agree. Query-time scoring is a linear scan over the authorised candidates. That is
fine at the seed scale and is a known bottleneck at 6,000 disputes a week (see the README).
"""

import json
import math
import re
import sqlite3
import zlib
from collections import Counter

DIMENSIONS = 1 << 18
# Unrelated queries reach 0.13 to 0.18 on this corpus (shared trigrams such as 'the' and 'ing'); genuine
# matches reach about 0.25. 0.2 separates them on the seed. Re-measure if the corpus changes.
MIN_SIMILARITY = 0.2
VECTOR_SCHEMA = """
CREATE TABLE IF NOT EXISTS search_vectors (
    doc_id TEXT PRIMARY KEY,
    vec TEXT NOT NULL
);
"""
_WORD = re.compile(r"[a-z0-9]{2,}")


class VectorUnavailable(RuntimeError):
    """The vector index cannot be read. Callers fall back to keyword search."""


def embed(text: str) -> dict[int, float]:
    counts: Counter[str] = Counter()
    for word in _WORD.findall(text.lower()):
        counts[f"w:{word}"] += 1
        padded = f" {word} "
        for i in range(len(padded) - 2):
            counts[f"t:{padded[i:i + 3]}"] += 1
    vector: dict[int, float] = {}
    for feature, count in counts.items():
        index = zlib.crc32(feature.encode("utf-8")) % DIMENSIONS
        vector[index] = vector.get(index, 0.0) + 1.0 + math.log(count)
    norm = math.sqrt(sum(w * w for w in vector.values()))
    if norm == 0:
        return {}
    return {index: round(weight / norm, 6) for index, weight in vector.items()}


def ensure_vector_table(connection: sqlite3.Connection) -> None:
    connection.executescript(VECTOR_SCHEMA)


def clear_vectors(connection: sqlite3.Connection) -> None:
    connection.execute("DELETE FROM search_vectors")


def write_vectors(connection: sqlite3.Connection, rows: list[tuple[str, str]]) -> None:
    """rows: (doc_id, masked text). Call inside the index rebuild transaction."""
    connection.executemany(
        "INSERT INTO search_vectors (doc_id, vec) VALUES (?, ?)",
        [(doc_id, json.dumps(embed(text), separators=(",", ":"))) for doc_id, text in rows],
    )


def similarity(query: dict[int, float], vector: dict[int, float]) -> float:
    if len(vector) < len(query):
        query, vector = vector, query
    return sum(weight * vector.get(index, 0.0) for index, weight in query.items())


def scored_candidates(
    connection: sqlite3.Connection, scope_sql: str, params: list[object], query_text: str, limit: int
) -> list[tuple[str, float]]:
    """Authorised chunks ranked by similarity to the query. Raises VectorUnavailable on any read failure."""
    query_vector = embed(query_text)
    if not query_vector:
        return []
    try:
        rows = connection.execute(
            f"""
            SELECT v.doc_id, v.vec FROM search_vectors v
            JOIN search_docs d ON d.doc_id = v.doc_id
            WHERE {scope_sql}
            """,
            params,
        ).fetchall()
    except sqlite3.Error as error:
        raise VectorUnavailable("vector index unreadable") from error
    scored = []
    for doc_id, raw in rows:
        score = similarity(query_vector, {int(k): v for k, v in json.loads(raw).items()})
        if score >= MIN_SIMILARITY:
            scored.append((doc_id, round(score, 4)))
    scored.sort(key=lambda item: (-item[1], item[0]))
    return scored[:limit]

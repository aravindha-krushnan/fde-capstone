"""Load the masked text of the evidence the caller is already authorised to see.

The caller passes the document IDs from dispute_evidence, which applies the scope rules. This module
only reads text for those IDs, so it does not widen access.
"""

import sqlite3
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Excerpt:
    label: str
    doc_id: str
    source_type: str
    citation: str
    text: str


def load_excerpts(database_path: Path, items: list[dict]) -> list[Excerpt]:
    """items: dicts from dispute_evidence with doc_id, source_type and citation.

    Returns excerpts labelled E1, E2, ... in the order given. Items with no stored text are dropped
    and reported by the caller through the count.
    """
    if not items:
        return []
    connection = sqlite3.connect(f"file:{database_path.as_posix()}?mode=ro", uri=True)
    try:
        placeholders = ", ".join("?" for _ in items)
        texts = dict(
            connection.execute(
                f"""
                SELECT d.doc_id, f.text FROM search_docs d
                JOIN search_fts f ON f.rowid = d.rowid
                WHERE d.doc_id IN ({placeholders})
                """,
                [item["doc_id"] for item in items],
            ).fetchall()
        )
    finally:
        connection.close()
    excerpts = []
    for index, item in enumerate(items, start=1):
        text = texts.get(item["doc_id"])
        if text is None:
            continue
        excerpts.append(
            Excerpt(
                label=f"E{index}",
                doc_id=item["doc_id"],
                source_type=item["source_type"],
                citation=item["citation"],
                text=text,
            )
        )
    return excerpts
